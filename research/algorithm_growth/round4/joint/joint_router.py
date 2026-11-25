"""Native account adapter for the H45 four-law whole-lot dispatch rule."""

from dataclasses import dataclass
from decimal import Decimal as D
import json
from pathlib import Path
import sys

import numpy as np


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
if str(WORK / 'route') not in sys.path and str(WORK / 'round4_route') not in sys.path:
    sys.path.extend(str(path) for path in (WORK / 'route', WORK / 'round4_route'))
from route import GRID, RiskRouter, add_risk_state, dispatch_packet, gross_buy_reservation, load_module, normalize


@dataclass(frozen=True)
class JointSituation:
    names: tuple[str, ...]
    design: dict[str, np.ndarray]
    validation: dict[str, np.ndarray]
    design_receipt: dict
    validation_receipt: dict


def worst_by_unit(laws):
    return {
        'var': max(stat['var'] for stat in laws.values()),
        'upper_var_95': max(stat['upper_var_95'] for stat in laws.values()),
        'es': max(stat['es'] for stat in laws.values()),
        'passes': all(stat['passes'] for stat in laws.values()),
    }


class JointRiskRouter(RiskRouter):
    def __init__(self, *, h43=None, h38=None, h32=None, robust=None):
        if robust is None:
            robust = WORK / 'robust' if (WORK / 'robust').is_dir() else WORK / 'round4_robust'
        super().__init__(h43=h43 or WORK / 'round3_routing/run.py',
                         h38=h38 or WORK / 'round3_risk/run.py',
                         h32=h32 or WORK / 'round2/risk/risk_h32.py')
        self.h45 = load_module('joint_h45', robust / 'run.py')
        self.plan = json.loads((robust / 'protocol.json').read_text())
        assert tuple(self.plan['grid']) == GRID

    def paths(self, *, names, history, design_seed, validation_seed):
        names, history = tuple(names), np.asarray(history, dtype=float)
        ordinal, remainder = divmod(design_seed - 430001, 100)
        if (not names or len(set(names)) != len(names) or history.shape != (253, len(names))
                or ordinal < 0 or remainder or validation_seed != 430002 + ordinal * 100):
            raise ValueError('Invalid synchronized closing history or H43 signal ordinal seed pair')
        laws = self.plan['laws']
        closes = {law['block_sessions']: self.h45.blocks(history, law['block_sessions'])
                  for law in laws if law['negative_terminal_amplification'] == 1}
        state = {'rank': ordinal, 'blocks': closes}
        design, design_receipts = self.h45.laws_for_split(state, laws, self.plan['randomization'], 'design')
        validation, validation_receipts = self.h45.laws_for_split(state, laws, self.plan['randomization'], 'validation')
        assert {x['seed'] for x in design_receipts.values()}.isdisjoint(x['seed'] for x in validation_receipts.values())
        return JointSituation(names, design, validation, design_receipts, validation_receipts)

    def select(self, *, signal, method, mode, held, prices, nav, cash, fee, orders, law):
        if mode != 'joint_h45':
            raise ValueError(f'Unexpected joint dispatch mode {mode}')
        held = {key: D(str(q)) for key, q in held.items() if q}
        prices = {key: D(str(p)) for key, p in prices.items()}
        orders = [(key, D(str(q)), D(str(limit))) for key, q, limit in orders]
        nav, cash, fee = map(lambda n: D(str(n)), (nav, cash, fee))
        normalize(held, orders, nav, cash, fee)
        packet = dispatch_packet(orders, cash, fee)
        if orders:
            dispatches, gross = self.h43.fixed_dispatches(packet, GRID, self.h38)
        else:
            dispatches = {ratio: (np.empty(0), {'orders_whole_lots': {}}) for ratio in GRID}
            gross = D(0)
        needed = held.keys() | set(packet['orders'])
        supported = set(law.names) if law is not None else set()
        missing = sorted((needed - supported) | {
            issue for issue in needed if issue not in prices or not prices[issue].is_finite() or prices[issue] <= 0
        })

        selected = None
        risk = {'status': 'unsupported_history', 'missing_issues': missing}
        if not missing and law is not None:
            state = add_risk_state(packet, held, orders, prices, nav, fee, law.names)
            design = {}
            for name, paths in law.design.items():
                curves = self.h43.payoff_terms(state, paths)
                design[name] = {ratio: self.h45.score(curves, fraction, self.h43, self.h32)
                                for ratio, (fraction, _) in dispatches.items()}
            selected = next((ratio for ratio in reversed(GRID) if all(scores[ratio]['passes'] for scores in design.values())), None)
            risk = {'status': 'scored' if selected is not None else 'no_joint_design_size_passes',
                    'design_draw': law.design_receipt, 'validation_draw': law.validation_receipt,
                    'design_grid_by_law': design}

        ratio = selected if selected is not None else '0.00'
        lots = dispatches[ratio][1]['orders_whole_lots']
        placed = [(issue, D(lots[issue]), limit) for issue, _, limit in orders if issue in lots]
        assert [(key, q, x) for key, q, x in placed if q < 0] == [(key, q, x) for key, q, x in orders if q < 0]
        reserve = gross_buy_reservation(placed, fee)
        assert reserve <= D(ratio) * gross <= cash

        # Validation is read only after the whole-lot packet has been constructed.
        if 'design_grid_by_law' in risk:
            validation = {}
            for name, paths in law.validation.items():
                curves = self.h43.payoff_terms(state, paths)
                validation[name] = {
                    'chosen_dispatch': self.h45.score(curves, dispatches[ratio][0], self.h43, self.h32),
                    'same_state_original': self.h45.score(curves, dispatches['1.00'][0], self.h43, self.h32),
                    'held_only': self.h43.stat(self.h32, curves[0]),
                }
            risk['validation_by_law'] = validation
            for source in ('chosen_dispatch', 'same_state_original', 'held_only'):
                risk[f'{source}_validation'] = worst_by_unit({law: stats[source] for law, stats in validation.items()})
            risk['independent_validation_rescues_positive_reservation'] = (
                selected is not None and reserve > 0 and risk['chosen_dispatch_validation']['passes']
                and not risk['same_state_original_validation']['passes']
            )

        return placed, {'signal': signal, 'method': method, 'mode': mode, 'chosen_design_ratio': selected,
                        'submitted_ratio': ratio, 'original_buy_reservation_usd': str(gross),
                        'submitted_buy_reservation_usd': str(reserve), **risk}
