"""Cross-check the H51 exposure-matched control and comparison trace summaries."""

import argparse
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path

from audit_archive import FEE, audit, settlement_dates, PFE, ROL, MET

D = Decimal
RATIOS = ('0.00', '0.25', '0.50', '0.75', '1.00')
JOINT = 'joint_h45'
CALIBRATION = '2017-10-02'


def cash_checks(ledger, prior, settlements):
    confirmed_execution_day = {d: item['after_trade']['execution_session'] for d, item in prior['decisions'].items()}
    reference = {}
    for signal, _ in ledger['orders_common']:
        execution = confirmed_execution_day[signal]
        holdings = {key: str(sum(D(units) for when, issue, units, _, _ in ledger['fills_common']
                                 if when <= execution and key == issue)) for key in (MET, PFE, ROL)}
        reference[signal] = {'after_trade': {'positions': holdings, 'execution_session': execution}}
    return audit({**ledger, 'decisions': reference}, settlements)


def verify_aggregates(ledger, statistics, keep, *, include_first_fill=True):
    daily = [row for row in ledger['daily_common'] if keep(row['date'])]
    days = {r['date'] for r in daily}
    if not include_first_fill:
        days.remove(daily[0]['date'])
    fills = [row for row in ledger['fills_common'] if row[0] in days]
    assert statistics['n'] == len(daily)
    nav = [D(row['nav_usd']) for row in daily]
    invested = [D(row['marked_positions_usd']) / equity for row, equity in zip(daily, nav, strict=True)]
    peak = nav[0]
    losses = []
    for value in nav:
        peak = max(peak, value)
        losses.append(1 - value / peak)
    assert D(statistics['start_usd']) == nav[0] and D(statistics['end_usd']) == nav[-1]
    assert D(statistics['net_return']) == nav[-1] / nav[0] - 1
    assert D(statistics['mean_marked_equity_fraction']) == sum(invested) / len(invested)
    assert D(statistics['segment_drawdown']) == max(losses)
    assert D(statistics['fees']) == sum(D(row[4]) for row in fills)
    assert D(statistics['turnover']) == sum(abs(D(row[2])) * D(row[3]) for row in fills)
    return sum(invested) / len(invested)


def normalized_orders(rows):
    return [(day, [(issue, D(qty), D(limit)) for issue, qty, limit in packet]) for day, packet in rows]


def normalized_fills(rows):
    return [(day, issue, D(qty), D(price), D(fee)) for day, issue, qty, price, fee in rows]


def normalized_day(row):
    fields = ('nav_usd', 'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
    return {**row, **{key: D(row[key]) for key in fields}, 'drawdown': D(row['drawdown']).quantize(D('1e-33'))}


def risk_checks(audits, ledger):
    orders = dict(ledger['orders_common'])
    counts = {'chosen': 0, 'missing': 0, 'no_feasible': 0, 'positive_pass': 0, 'positive_rescue': 0}
    for day, row in audits.items():
        held = orders[day]
        reserve = sum(D(qty) * D(limit) * (1 + FEE) for _, qty, limit in held if D(qty) > 0)
        assert reserve == D(row['submitted_buy_reservation_usd'])
        raw = D(row['original_buy_reservation_usd'])
        assert reserve <= D(row['submitted_ratio']) * raw
        if row['status'] == 'unsupported_history':
            assert not reserve and row['missing_issues']
            counts['missing'] += 1
            continue
        grid = dict(row['design_grid_by_law'])
        expected = [ratio for ratio in RATIOS if all(scores[ratio]['passes'] for scores in grid.values())]
        assert row['chosen_design_ratio'] == (expected[-1] if expected else None)
        c = {a['seed'] for a in row['design_draw'].values()}
        q = {a['seed'] for a in row['validation_draw'].values()}
        assert c.isdisjoint(q)
        passed = all(values['chosen_dispatch']['passes'] for values in row['validation_by_law'].values())
        full_passed = all(values['same_state_original']['passes'] for values in row['validation_by_law'].values())
        rescue = bool(passed and reserve and not full_passed)
        assert row['independent_validation_rescues_positive_reservation'] == rescue
        counts['chosen' if expected else 'no_feasible'] += 1
        counts['positive_pass'] += bool(passed and reserve)
        counts['positive_rescue'] += rescue
    return counts


def run(result, archive, settlements):
    common = result['common_valuation']
    end = common['last']
    summary = result['monetary']
    original_schedule = archive['completed_months_schedule']
    cutoff_intervals = sum(CALIBRATION <= open_ <= close <= end for open_, close in original_schedule)
    assert summary['evaluation_months'] == cutoff_intervals
    review = {}
    for method, arms in result['traces'].items():
        native = archive['methods'][method]
        original = arms['1.00']
        for key, normalize in (('orders_common', normalized_orders), ('fills_common', normalized_fills)):
            observed = original[key]
            reference = [row for row in native[key] if row[0] <= end]
            assert normalize(observed) == normalize(reference), (method, key)
        assert list(map(normalized_day, original['daily_common'])) == [
            normalized_day(row) for row in native['daily_common'] if row['date'] <= end]
        assert len(original['daily_common']) == common['dates']
        assert all(arm['daily_common'][-1]['date'] == end for arm in arms.values())
        counts = {mode: cash_checks(branch, native, settlements)
                  for mode, branch in arms.items()}
        review[method] = {'independent_cash_series': counts,
                          'independent_risk_counts': risk_checks(result['joint_risk'][method], arms[JOINT])}
        if not summary['compared']:
            continue
        saved = summary['methods'][method]
        totals = {}
        for mode, arm in arms.items():
            outcome = saved['outcomes'][mode]
            verify_aggregates(arm, outcome['full'], lambda _: True)
            totals[mode] = verify_aggregates(arm, outcome['calibration'], lambda day: day <= CALIBRATION)
            verify_aggregates(arm, outcome['evaluation'], lambda day: day >= CALIBRATION, include_first_fill=False)
        fixed = min(RATIOS[1:], key=lambda ratio: (abs(totals[ratio] - totals[JOINT]), D(ratio)))
        assert fixed == saved['exposure_matched_fixed_ratio']
        evaluation = saved['outcomes']
        matched, h48 = (evaluation[x]['evaluation'] for x in (fixed, JOINT))
        review[method] |= {
            'calibrated_fraction': fixed,
            'mean_calibration_equity_share_delta': str(totals[JOINT] - totals[fixed]),
            'joint_minus_matched_evaluation_return': str(D(h48['net_return']) - D(matched['net_return'])),
            'joint_minus_matched_evaluation_drawdown': str(D(h48['segment_drawdown']) - D(matched['segment_drawdown'])),
        }
    return review


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--result', type=Path, required=True)
    cli.add_argument('--original', type=Path, required=True)
    cli.add_argument('--calendars', type=Path, required=True)
    args = cli.parse_args()
    read = lambda path: json.loads(gzip.decompress(path.read_bytes()))
    with localcontext() as money:
        money.prec = 40
        evidence = run(read(args.result), read(args.original), settlement_dates(args.calendars))
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    main()
