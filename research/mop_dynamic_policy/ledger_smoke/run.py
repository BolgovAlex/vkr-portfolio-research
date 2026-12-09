"""Repeat the two-signal nominal S04/S09 ledger integration check."""

from argparse import ArgumentParser
from csv import DictReader
from datetime import date
from decimal import localcontext
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from tools.s09 import conditional_path_2020 as s09
from tools.s09 import released_2020_crosscheck as released
from tools.s09 import wide_2020_risk_gate as gate
from tools.s09.wide_2020_first_trade import ledger_hash
from tools.stage_close.s03 import ROOT, file_info, load_json

D = s09.D
SCHEDULE = {date(2019, 12, 31): date(2020, 1, 2), date(2020, 1, 31): date(2020, 2, 3)}
START = min(SCHEDULE)
END = max(SCHEDULE.values())
WEIGHTS = s09.OUT / 'weights.csv'
OUT = Path(__file__).with_name('receipt.json')


def fixed_targets():
    with WEIGHTS.open(encoding='utf-8', newline='') as stream:
        roster = sorted(row['security_id'] for row in DictReader(stream)
                        if row['case'] == 'cash' and row['signal_date'] == str(START))
    assert len(roster) == len(set(roster)) == 16
    return {day: dict.fromkeys(roster, D('0.05')) for day in SCHEDULE}


def reduce_orders(orders, fraction):
    adjusted = [(key, D(int(quantity * fraction)), limit) for key, quantity, limit in orders]
    return tuple(line for line in adjusted if line[1])


def replay_targets(inputs, settings, target_policy, *, name, order_fraction=D(1), package_policy=None):
    """Replay a deterministic day/holdings/prices/NAV/cash policy on a restricted S04 tape."""
    order_fraction = D(str(order_fraction))
    if order_fraction not in (D(1), D('0.5')):
        raise ValueError('Supported order fractions are 1 and 0.5')
    if package_policy is not None and order_fraction != 1:
        raise ValueError('Use either a package policy or an order fraction')
    band = D(settings['limit_band'])
    references = {
        day: {key: D(str(price)) for key, price in
              signal.set_index('security_id').close_nominal_candidate_usd.items()}
        for day, signal in inputs[2].items()
    }
    signals = {}

    def select(day, held, prices, nav, cash):
        targets = {key: D(str(value)) for key, value in target_policy(day, held, prices, nav, cash).items()}
        if (targets.keys() - prices.keys()
                or any(not value.is_finite() or value < 0 for value in targets.values())
                or any(not prices[key].is_finite() or prices[key] <= 0 for key in targets)
                or sum(targets.values()) > 1):
            raise ValueError(f'Invalid target weights on {day}')
        return targets

    def submit(state, signal, nav, cash, policy, plan, fee, *, round_limits):
        assert round_limits and policy == name
        day = signal.signal_date.iloc[0].date()
        held = {key: value for key, value in state.positions.items() if value}
        prices = {**references[day], **{key: state.marks[key].value for key in held}}
        targets = select(day, held, prices, nav, cash)
        orders = s09.nominal_orders(targets, prices, held, nav, cash, fee, band)
        signals[day] = {
            'positions': held,
            'nav_usd': nav,
            'settled_cash_usd': cash,
            'unsettled_sales_usd': state.cash - cash,
            'dividend_receivables_usd': sum(
                (claim.amount for claim in state.receivables.values()), D(0)),
            'full_local_orders': tuple(orders),
            'targets': targets,
        }
        if package_policy is not None:
            orders, package_audit = package_policy(day, held, prices, nav, cash, fee, orders)
            signals[day]['package_audit'] = package_audit
        return orders if order_fraction == 1 else reduce_orders(orders, order_fraction)

    def verify_orders(case, plan, signal, held, closing, nav, cash, fund_ids, fee):
        day = signal.signal_date.iloc[0].date()
        observed = signals[day]
        assert observed['positions'] == held and observed['settled_cash_usd'] == cash
        assert abs(observed['nav_usd'] - nav) < D('1e-22')
        prices = {**references[day], **{key: closing[key] for key in held}}
        targets = select(day, held, prices, nav, cash)
        assert observed['targets'] == targets
        full = s09.independent_orders(targets, prices, held, nav, cash, fee, band)
        assert observed['full_local_orders'] == full
        if package_policy is not None:
            selected, package_audit = package_policy(day, held, prices, nav, cash, fee, full)
            assert observed['package_audit'] == package_audit
            return selected
        if order_fraction == 1:
            return full
        # The control rounds toward zero. Check it independently using half of whole shares.
        expected = [(key, (abs(quantity) // 2) * (1 if quantity > 0 else -1), limit)
                    for key, quantity, limit in full]
        return tuple(line for line in expected if line[1])

    with localcontext() as context:
        context.prec = 40
        with patch.object(s09.ENGINE, 'order_batch', submit):
            trace = s09.ENGINE.replay(
                settings, inputs, start=date.fromisoformat(settings['first_session']), policy=name,
                bps=settings['commission_bps_per_side'],
            )
        with patch.object(s09.VERIFIER, 'recalculate_orders', verify_orders):
            accounting, reconciled = s09.VERIFIER.reconcile({'name': name}, settings, inputs, trace, {})
    return trace, accounting, reconciled, signals


def run_branch(name, fraction, targets, inputs, settings):
    def fixed_policy(day, held, prices, nav, cash):
        return targets[day]

    trace, accounting, reconciled, signals = replay_targets(
        inputs, settings, fixed_policy, name=name, order_fraction=fraction,
    )
    summary, batches, fills, _ = trace
    if summary['unknown']:
        raise RuntimeError(f"S04 stopped before the end: {summary['unknown']}")
    by_day = {row['date']: row for row in reconciled}
    assert list(by_day) == list(inputs[3]) and len(by_day) == 23
    assert list(signals) == list(targets) == [day for day, _, _ in batches]
    filled_states = dict(gate.positions_after_fills(inputs, trace, set(SCHEDULE.values())))
    opportunities = []
    for day, _, orders in batches:
        execution = SCHEDULE[day]
        filled = [fill for fill in fills if fill[0] == execution]
        assert orders and filled
        assert fraction == 1 or tuple(orders) != signals[day]['full_local_orders']
        for field in ('unsettled_sales_usd', 'dividend_receivables_usd'):
            assert signals[day][field] == by_day[day][field]
        full = signals[day]['full_local_orders']
        opportunities.append({
            'signal': day, 'execution': execution,
            'before_orders': {key: value for key, value in signals[day].items()
                              if key not in ('full_local_orders', 'targets')},
            'after_execution': {**by_day[execution], 'positions': filled_states[execution]['positions']},
            'full_local_order_lines': len(full),
            'submitted_order_lines': len(orders),
            'submitted_buy_shares': sum(qty for _, qty, _ in orders if qty > 0),
            'submitted_sale_shares': sum(-qty for _, qty, _ in orders if qty < 0),
            'filled_lines': len(filled),
            'filled_sale_lines': sum(qty < 0 for _, _, qty, _, _ in filled),
            'fees_usd': sum(fill[-1] for fill in filled),
        })
    return {
        'order_fraction': fraction,
        'refusals': summary['refusals'],
        'reconciliation': accounting,
        'opportunities': opportunities,
        'sha256': {
            'unreduced_local_batches': ledger_hash([(day, row['full_local_orders'])
                                                    for day, row in signals.items()]),
            'submitted_batches': ledger_hash(batches),
            'fills': ledger_hash(fills),
            'reconciled_daily_states': ledger_hash(reconciled),
        },
    }


def frozen_receipts(source_paths):
    joint = s09.joint
    baseline = load_json(joint.stock.BASELINE)
    rows = {row['path']: row for row in [*baseline['inputs'], baseline['code']]}
    for path in source_paths:
        if path.relative_to(ROOT).as_posix() not in rows:
            row = file_info(path)
            rows[row['path']] = row
    return [rows[path] for path in sorted(rows)]


def run():
    targets = fixed_targets()
    plan = load_json(s09.PROTOCOL)
    settings_file, rule_file = (ROOT / plan[key] for key in ('s04_protocol', 's06_protocol'))
    settings = load_json(settings_file)
    raw, windows = gate.shared_inputs(settings, load_json(rule_file), END)
    inputs, settings = gate.through(raw, settings, END)
    assert list(inputs[2]) == list(SCHEDULE) and len(inputs[3]) == 23
    for day, signal in inputs[2].items():
        assert signal.next_scheduled_session.dt.date.unique().tolist() == [SCHEDULE[day]]
        assert targets[day].keys() <= set(windows[day][0])
    branches = {
        name: run_branch(name, D(fraction), targets, inputs, settings)
        for name, fraction in (('standard', '1'), ('half_orders', '0.5'))
    }

    inputs_used = frozen_receipts((
        WEIGHTS, s09.PROTOCOL, settings_file, rule_file, *inputs[-1],
        released.ADMISSIONS, released.BARS, released.WINDOWS, released.MANIFEST,
        s09.s06_scenarios.CALENDAR, s09.joint.stock.BASELINE, s09.joint.stock.aon.SOURCE,
        s09.joint.aph.OVERLAY, s09.joint.funds.CALENDAR,
        s09.joint.funds.QUOTES, s09.joint.funds.TERMS,
    ))
    return {
        'source_revision': '8984f5196b845eef27717e7a8b41c98f0aa24b31',
        'code': file_info(Path(__file__)),
        'protocol': file_info(Path(__file__).with_name('PROTOCOL.md')),
        'runtime': {'python': python_version(), **{name: version(name) for name in
                    ('numpy', 'pandas', 'pyarrow', 'scipy', 'threadpoolctl')}},
        'execution_mode': 'conditional_next_close',
        'settings': {key: settings[key] for key in
                     ('first_session', 'last_session', 'initial_capital_usd',
                      'commission_bps_per_side', 'limit_band')},
        'target_weights': {str(day): weights for day, weights in targets.items()},
        'signal_support_counts': {str(day): len(windows[day][0]) for day in targets},
        'inputs': inputs_used,
        'branches': branches,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--output', type=Path, default=OUT)
    mode.add_argument('--check', action='store_true', help='Compare with the saved receipt')
    args = parser.parse_args()
    receipt = (json.dumps(run(), default=str, sort_keys=True, indent=2) + '\n').encode('utf-8')
    if args.check:
        if receipt != OUT.read_bytes():
            raise SystemExit('Replayed receipt differs from receipt.json')
        print('Replayed receipt matches receipt.json')
    else:
        args.output.write_bytes(receipt)


if __name__ == '__main__':
    main()
