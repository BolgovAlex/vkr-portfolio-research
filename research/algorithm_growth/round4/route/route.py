"""Live signal adapter for H43 proportional buy sizing."""

from dataclasses import dataclass
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location

import numpy as np


D = Decimal
GRID = ('0.00', '0.25', '0.50', '0.75', '1.00')
MODES = ('original', 'static_75', 'h43')


def load_module(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load {name} from {path}')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True)
class Situation:
    names: tuple
    design: np.ndarray
    validation: np.ndarray
    design_receipt: str
    validation_receipt: str


def gross_buy_reservation(orders, fee):
    return sum((q * limit * (1 + fee) for _, q, limit in orders if q > 0), D(0))


def normalize(held, orders, nav, cash, fee):
    if not (nav > 0 and cash >= 0 and 0 <= fee < 1):
        raise ValueError('Invalid account NAV, settled cash or fee')
    if len({issue for issue, _, _ in orders}) != len(orders):
        raise ValueError('Each issue must occur at most once in the packet')
    for issue, qty, limit in orders:
        if not (qty.is_finite() and qty and qty == qty.to_integral_value() and limit.is_finite() and limit > 0):
            raise ValueError(f'Invalid order for {issue}')
        if qty < 0 and -qty > held.get(issue, D(0)):
            raise ValueError(f'Order exceeds the current holding of {issue}')
    if gross_buy_reservation(orders, fee) > cash:
        raise ValueError('Original packet exceeds available settled cash')


def dispatch_packet(orders, cash, fee):
    return {
        'orders': [issue for issue, _, _ in orders],
        'quantities': np.array([float(abs(qty)) for _, qty, _ in orders]),
        'buy_reservations_decimal': [
            qty * limit * (1 + fee) if qty > 0 else D(0) for _, qty, limit in orders
        ],
        'cash': cash,
    }


def add_risk_state(packet, held, orders, prices, nav, fee, names):
    loc = {issue: pos for pos, issue in enumerate(names)}
    shares = np.array([float(held.get(issue, 0) * prices[issue] / nav)
                       if issue in held else 0. for issue in names])
    transition = np.array([
        float((qty * (limit - prices[issue]) + abs(qty) * limit * fee) / nav)
        for issue, qty, limit in orders
    ])
    if np.any(transition < 0):
        raise ValueError('Risk requires a limit on the adverse side of its current mark')
    return {
        **packet,
        'base_weights': shares,
        'ordered_columns': np.array([loc[issue] for issue, _, _ in orders], dtype=int),
        'payoff_weights': np.array([float(qty * prices[issue] / nav) for issue, qty, _ in orders]),
        'transition_weights': transition,
    }


class RiskRouter:
    def __init__(self, *, h43, h38, h32, profile='conservative'):
        self.h43 = load_module('archived_h43', h43)
        self.h38 = load_module('archived_h38', h38)
        self.h32 = load_module('archived_h32', h32)
        self.profile = self.h32.PROFILES[profile]

    def paths(self, *, names, history, design_seed, validation_seed):
        names = tuple(names)
        if not names or len(set(names)) != len(names) or design_seed == validation_seed:
            raise ValueError('Common history requires distinct issues and separate simulation seeds')
        history = np.asarray(history, dtype=float)
        if history.shape != (253, len(names)):
            raise ValueError('Expected 253 synchronized closing observations for every eligible issue')
        law = self.h43.log_law(history)
        design, design_key = self.h43.sample(law, design_seed, 2048)
        validation, validation_key = self.h43.sample(law, validation_seed, 2048)
        assert design_key != validation_key
        return Situation(names, design, validation, design_key, validation_key)

    def select(self, *, signal, method, mode, held, prices, nav, cash, fee, orders, law):
        if mode not in MODES:
            raise ValueError(f'Unknown dispatch mode {mode}')
        held = {key: D(str(q)) for key, q in held.items() if q}
        prices = {key: D(str(p)) for key, p in prices.items()}
        orders = [(key, D(str(q)), D(str(limit))) for key, q, limit in orders]
        nav, cash, fee = map(lambda n: D(str(n)), (nav, cash, fee))
        normalize(held, orders, nav, cash, fee)
        packet = dispatch_packet(orders, cash, fee)
        if orders:
            dispatches, gross = self.h43.fixed_dispatches(packet, GRID, self.h38)
        else:
            gross = D(0)
            dispatches = {ratio: (np.empty(0), {'orders_whole_lots': {}}) for ratio in GRID}
        needed = held.keys() | set(packet['orders'])
        supported = set(law.names) if law is not None else set()
        missing = sorted((needed - supported) | {
            issue for issue in needed if issue not in prices or not prices[issue].is_finite() or prices[issue] <= 0
        })
        risk = {'status': 'unsupported_history', 'missing_issues': missing}
        chosen = None
        if not missing and law is not None:
            state = add_risk_state(packet, held, orders, prices, nav, fee, law.names)
            design_base, design_terms = self.h43.payoff_terms(state, law.design)
            stats = self.h32.stats
            envelope = self.h43.envelope
            sizes = {ratio: item[0] for ratio, item in dispatches.items()}
            grid = {ratio: stats(envelope(design_base, design_terms, sizes[ratio]), *self.profile)
                    for ratio in GRID}
            chosen = next((ratio for ratio in reversed(GRID) if grid[ratio]['passes']), None)
            risk = {'status': 'scored' if chosen is not None else 'no_design_size_passes',
                    'design_draw': law.design_receipt, 'validation_draw': law.validation_receipt,
                    'held_only_design': stats(design_base, *self.profile), 'design_grid': grid}
        ratio = {'original': '1.00', 'static_75': '0.75', 'h43': chosen or '0.00'}[mode]
        if 'design_grid' in risk:
            validation_base, validation_terms = self.h43.payoff_terms(state, law.validation)
            risk.update({
                'held_only_validation': stats(validation_base, *self.profile),
                'chosen_dispatch_validation': stats(envelope(validation_base, validation_terms, sizes[ratio]), *self.profile),
                'same_state_original_validation': stats(envelope(validation_base, validation_terms, sizes['1.00']), *self.profile),
            })
        # Original limits and order ordering are preserved even when quantities change.
        lots = dispatches[ratio][1]['orders_whole_lots']
        placed = [(issue, D(lots[issue]), limit) for issue, _, limit in orders if issue in lots]
        if mode == 'original':
            assert orders == placed
        reserve = gross_buy_reservation(placed, fee)
        assert reserve <= D(ratio) * gross <= cash
        return placed, {'signal': signal, 'method': method, 'mode': mode, 'chosen_design_ratio': chosen,
                        'submitted_ratio': ratio, 'original_buy_reservation_usd': str(gross),
                        'submitted_buy_reservation_usd': str(reserve), **risk}
