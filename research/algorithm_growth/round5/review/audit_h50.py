"""Read-only check of H50 common calendars, cash/rights traces, and model routing decisions."""

import argparse
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path

from audit_archive import FEE, PFE, ROL, audit, settlement_dates

D = Decimal
METHODS = ('kelly', 'markowitz')
CANDIDATES = ('original', 'static_25', 'static_50', 'static_75', 'joint_h45')
RATIOS = ('0.00', '0.25', '0.50', '0.75', '1.00')
MID = '2020-06-30'


def settlements_and_scheduled_trades(ledger):
    daily = [row['date'] for row in ledger['daily_common']]
    dated = dict(zip(daily[:-1], daily[1:], strict=True))
    decisions = {}
    for signal, _ in ledger['orders_common']:
        execution = dated[signal]
        holdings = {
            key: str(sum(D(qty) for when, issue, qty, _, _ in ledger['fills_common']
                         if when <= execution and key == issue)) for key in (PFE, ROL)
        }
        decisions[signal] = {'after_trade': {'positions': holdings, 'execution_session': execution}}
    return decisions


def check_aggregate(ledger, stats, predicate):
    daily = [row for row in ledger['daily_common'] if predicate(row['date'])]
    date_set = {row['date'] for row in daily}
    fills = [row for row in ledger['fills_common'] if row[0] in date_set]
    assert stats['marks'] == len(daily) and stats['fills'] == len(fills)
    for key, i in (('first_day', 0), ('last_day', -1)):
        assert stats[key] == daily[i]['date']
    nav = [D(row['nav_usd']) for row in daily]
    assert D(stats['terminal_nav_usd']) == nav[-1]
    assert D(stats['return']) == nav[-1] / nav[0] - 1
    assert D(stats['fees_usd']) == sum(D(r[4]) for r in fills)
    assert D(stats['turnover_usd']) == sum(abs(D(r[2])) * D(r[3]) for r in fills)
    shares = sum(D(row['marked_positions_usd']) / n for row, n in zip(daily, nav, strict=True)) / len(daily)
    assert D(stats['average_daily_marked_equity_share']) == shares
    peak = nav[0]
    dd = D(0)
    for value in nav:
        peak = max(peak, value)
        dd = max(dd, 1 - value / peak)
    assert D(stats['maximum_drawdown']) == dd


def model_checks(method):
    observed = method['joint_signal_risk']
    ledger = method['ledgers_by_mode']['joint_h45']
    orders = dict(ledger['orders_common'])
    result = {'scored': 0, 'unsupported': 0, 'no_size': 0, 'validated_positive': 0,
              'positive_rescues': 0, 'fallback_validation_passes': 0, 'all_law_validation_failures': 0}
    for signal, data in observed.items():
        status = data['status']
        bundle = orders[signal]
        reserve = sum(D(qty) * D(limit) * (1 + FEE)
                      for _, qty, limit in bundle if D(qty) > 0)
        full = D(data['original_buy_reservation_usd'])
        assert D(data['submitted_buy_reservation_usd']) == reserve
        if status == 'unsupported_history':
            assert not reserve and data['missing_issues'] and data['chosen_design_ratio'] is None
            result['unsupported'] += 1
            continue
        measures = data['design_grid_by_law']
        choose = next((size for size in reversed(RATIOS) if all(m[size]['passes'] for m in measures.values())), None)
        assert choose == data['chosen_design_ratio'] and reserve <= D(choose or '0') * full
        assert data['submitted_ratio'] == (choose or '0.00')
        assert {item['seed'] for item in data['design_draw'].values()}.isdisjoint(
            {item['seed'] for item in data['validation_draw'].values()})
        validation = data['validation_by_law']
        passes = all(v['chosen_dispatch']['passes'] for v in validation.values())
        baseline = all(v['same_state_original']['passes'] for v in validation.values())
        newly_valid_positive = bool(reserve > 0 and passes and not baseline)
        assert data['independent_validation_rescues_positive_reservation'] == newly_valid_positive
        result['positive_rescues'] += newly_valid_positive
        result['validated_positive'] += bool(reserve > 0 and passes)
        result['scored' if choose is not None else 'no_size'] += 1
        result['fallback_validation_passes'] += choose is None and passes
        result['all_law_validation_failures'] += not passes
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--result', type=Path, required=True)
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--calendars', type=Path, required=True)
    args = parser.parse_args()
    read = lambda file: json.loads(gzip.decompress(file.read_bytes()))
    result, release = read(args.result), read(args.original)['pvh_cases']['2020-03-19']['methods']
    dates = settlement_dates(args.calendars)
    metrics = {}
    with localcontext() as ctx:
        ctx.prec = 40
        for method_id in METHODS:
            method, prior = result['methods'][method_id], release[method_id]
            for key, values in method['ledgers_by_mode']['original'].items():
                assert values == prior[key]
            branches = {}
            common = [row['date'] for row in prior['daily_common']]
            for mode in CANDIDATES:
                branch = method['ledgers_by_mode'][mode]
                assert [row['date'] for row in branch['daily_common']] == common
                restored = settlements_and_scheduled_trades(branch)
                branches[mode] = audit({**branch, 'decisions': restored}, dates)
                stats = method['arms'][mode]
                check_aggregate(branch, stats['full_common'], lambda _: True)
                check_aggregate(branch, stats['first_half'], lambda session: session <= MID)
                check_aggregate(branch, stats['second_half_from_june_close'], lambda session: session >= MID)
            metrics[method_id] = {
                'ledger_checks': branches,
                'validation': model_checks(method),
            }
        fixture = result['locked_pfe_fixture']
        assert D(fixture['entitlement_units']) == D(fixture['parent_shares']) * D('0.124079')
        assert D(fixture['grant_value_usd']) == D(fixture['entitlement_units']) * D('16.34')
        assert fixture['locked_instrument_never_ordered_or_executed'] is True
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
