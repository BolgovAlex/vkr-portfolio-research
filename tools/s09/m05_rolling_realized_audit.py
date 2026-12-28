"""Enumerate realized 252-session losses on the existing broad M03 books."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
COMPLETION = ROOT / 'research/completion'
OUT = COMPLETION / 'm05_rolling_realized_audit'
LONG = COMPLETION / 'm03_long_common/holding_edition.json.gz'
LONG_PROTOCOL = COMPLETION / 'm03_long_common/protocol.json'
YEAR = COMPLETION / 'm03_wide_development/year_end.json.gz'
ANCHORS = COMPLETION / 'm05_feedback_pilot/realized_windows.json'
SETTINGS = ROOT / 'research/studies/path_allocation/protocol.json'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
CONVENTIONS = ['2020-03-03', '2020-03-19']
NAV_COMPONENTS = ['settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd']


def read_json(path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == '.gz' else data)


def receipt(path):
    data = path.read_bytes()
    return {'path': str(path.relative_to(ROOT)), 'bytes': len(data), 'sha256': sha256(data).hexdigest()}


def period_bounds(marks, horizon):
    return [(index, index + horizon) for index in range(len(marks) - horizon)]


def check_intervals(periods, horizon, number_of_marks, chosen):
    # Exhaustive dynamic programming computes the optimal number independently of the greedy sample.
    best_ending_by_mark = [0] * number_of_marks
    for first, last in periods:
        assert last - first == horizon
        best_ending_by_mark[last] = max(best_ending_by_mark[last - 1], 1 + best_ending_by_mark[first])
    assert len(chosen) == best_ending_by_mark[-1] == (number_of_marks - 1) // horizon
    assert all(right[0] >= left[1] for left, right in zip(chosen, chosen[1:]))


def measure(policy, trace, dates, periods, limits):
    assert trace['stop'] is None and trace['reconciled_marks'] == len(dates)
    assert [row['date'] for row in trace['daily_common']] == dates
    nav = [Decimal(row['nav_usd']) for row in trace['daily_common']]
    assert all(value > 0 for value in nav)
    # Positions and receivables remain part of each inherited starting book.
    for row, value in zip(trace['daily_common'], nav):
        reconciliation = sum(Decimal(row[field]) for field in NAV_COMPONENTS)
        assert abs(reconciliation - value) <= Decimal('1e-20')
    fills = defaultdict(list)
    for day, _, _, _, fee in trace['fills_common']:
        fills[day].append(Decimal(fee))
    assert fills.keys() <= set(dates)

    rows = []
    for first, last in periods:
        origin, terminal = nav[first], nav[last]
        path = nav[first:last + 1]
        terminal_loss = 1 - terminal / origin
        floor_loss = 1 - min(path) / origin
        peak = origin
        maximum_drawdown = Decimal(0)
        for mark in path:
            peak = max(peak, mark)
            maximum_drawdown = max(maximum_drawdown, 1 - mark / peak)
        trade_fees = [fee for day in dates[first + 1:last + 1] for fee in fills.get(day, [])]
        rows.append({'policy': policy, 'origin': dates[first], 'terminal': dates[last],
                     'origin_nav_usd': origin, 'terminal_nav_usd': terminal,
                     'terminal_loss_fraction': terminal_loss, 'floor_loss_fraction': floor_loss,
                     'maximum_drawdown_fraction': maximum_drawdown,
                     'fills_after_origin': len(trade_fees), 'fees_after_origin_usd': sum(trade_fees, Decimal(0)),
                     **{f'terminal_exceeds_{key}': origin * (1 - limit) > terminal for key, limit in limits.items()},
                     **{f'floor_touched_{key}': origin * (1 - limit) >= min(path) for key, limit in limits.items()}})
        ratio = 1 - Fraction(terminal) / Fraction(origin)
        assert abs(terminal_loss - Decimal(ratio.numerator) / Decimal(ratio.denominator)) <= Decimal('1e-48')
        assert all(rows[-1][f'terminal_exceeds_{key}'] == (ratio > Fraction(limit))
                   for key, limit in limits.items())
    return rows


def summarize(rows, limits):
    def maximum(field):
        row = max(rows, key=lambda value: value[field])
        return {'origin': row['origin'], 'terminal': row['terminal'], 'fraction': str(row[field])}

    return {'windows': len(rows), 'maximum_realized_terminal_loss': maximum('terminal_loss_fraction'),
            'maximum_realized_loss_from_origin': maximum('floor_loss_fraction'),
            'maximum_realized_drawdown': maximum('maximum_drawdown_fraction'),
            'terminal_exceedances': {key: sum(row[f'terminal_exceeds_{key}'] for row in rows) for key in limits},
            'floor_touches': {key: sum(row[f'floor_touched_{key}'] for row in rows) for key in limits}}


def measure_tape(name, convention, methods, roster, calendar, horizon, limits):
    dates = [row['date'] for row in methods['cash']['daily_common']]
    left, right = calendar.index(dates[0]), calendar.index(dates[-1])
    assert dates == calendar[left:right + 1]
    periods = period_bounds(dates, horizon)
    chosen = [(first, first + horizon) for first in range(0, len(dates) - horizon, horizon)]
    check_intervals(periods, horizon, len(dates), chosen)
    outcomes = [row for policy, trace in sorted(methods.items())
                for row in measure(policy, trace, dates, periods, limits)]
    sample = [{'origin': dates[first], 'terminal': dates[last]} for first, last in chosen]
    for row in outcomes:
        row.update(tape=name, cash_event_convention=convention)
    result = {'tape': name, 'cash_event_convention': convention, 'origin_close': dates[0], 'last_close': dates[-1],
              'valuation_closes': len(dates), 'return_sessions': len(dates) - 1, 'rolling_windows_per_policy': len(periods),
              'maximum_disjoint_return_windows': len(chosen), 'earliest_disjoint_windows': sample,
              'dated_signal_widths': roster, 'minimum_width': min(roster.values()), 'maximum_width': max(roster.values()),
              'policies': {policy: summarize([row for row in outcomes if row['policy'] == policy], limits)
                           for policy in sorted(methods)}}
    return result, outcomes


def check_anchors(outcomes):
    prior = read_json(ANCHORS)['windows']
    by_origin = {(row['cash_event_convention'], row['origin'], row['policy']): row for row in outcomes}
    verified = 0
    for origin, policies in prior.items():
        for expected in policies:
            convention = CONVENTIONS[0] if origin == '2019-12-31' else 'long_archive'
            actual = by_origin[convention, origin, expected['policy']]
            assert actual['terminal'] == expected['terminal_close']
            assert actual['fills_after_origin'] == expected['fills']
            for field, original in [('terminal_loss_fraction', 'relative_terminal_loss'),
                                    ('maximum_drawdown_fraction', 'maximum_drawdown_from_running_peak'),
                                    ('fees_after_origin_usd', 'fees_usd')]:
                assert actual[field] == Decimal(expected[original]), (field, origin, expected['policy'])
            verified += 1
    return verified


def run():
    long, year, settings = (read_json(path) for path in [LONG, YEAR, SETTINGS])
    assert read_json(LONG_PROTOCOL)['profile'] == year['profile'] == 'moderate'
    limits = {key: Decimal(str(profile['annual_loss_limit'])) for key, profile in settings['profiles'].items()}
    confidence = {key: Decimal(str(profile['var_confidence'])) for key, profile in settings['profiles'].items()}
    horizon = settings['sessions_per_year']
    with CALENDAR.open(newline='') as stream:
        calendar = [row['date'] for row in csv.DictReader(stream)]
    assert calendar == sorted(set(calendar))
    rolling, outcomes = [], []
    tapes = [('2017_to_2019', 'long_archive', long['methods'],
              {day: row['candidates_price_only'] for day, row in long['coverage'].items()})]
    assert set(CONVENTIONS) == year['pvh_cases'].keys()
    tapes.extend(('2020', convention, year['pvh_cases'][convention]['methods'], year['roster_by_signal'])
                 for convention in CONVENTIONS)
    for name, convention, methods, roster in tapes:
        assert methods.keys() == long['methods'].keys()
        result, rows = measure_tape(name, convention, methods, roster, calendar, horizon, limits)
        rolling.append(result)
        outcomes.extend(rows)
    assert rolling[0]['last_close'] < rolling[1]['origin_close']
    assert all(rolling[1][key] == rolling[2][key] for key in ('origin_close', 'last_close', 'valuation_closes',
                                                               'return_sessions', 'rolling_windows_per_policy',
                                                               'earliest_disjoint_windows', 'dated_signal_widths'))
    assert all(row['origin_nav_usd'] == row['terminal_nav_usd'] == 100_000 and row['fills_after_origin'] == 0
               for row in outcomes if row['policy'] == 'cash')
    assert len(outcomes) == len({tuple(row[key] for key in ('tape', 'cash_event_convention', 'origin', 'policy'))
                                 for row in outcomes})
    disjoint_count = sum(tape['maximum_disjoint_return_windows'] for tape in rolling[:2])
    iid_minimum = {key: next(n for n in range(1, 1000) if 1 - alpha ** n >= Decimal('.95'))
                   for key, alpha in confidence.items()}
    union_periods = {(row['origin'], row['terminal']) for row in outcomes}
    summary = {'horizon_return_sessions': horizon, 'actual_book_profile': 'moderate',
               'terminal_thresholds': {key: str(limit) for key, limit in limits.items()},
               'window_metric': '1 - terminal NAV / inherited origin NAV, at daily closes, after actual modeled fees',
               'unique_historical_date_windows': len(union_periods), 'maximum_calendar_disjoint_windows': disjoint_count,
               'conditional_iid_sample_size_for_finite_95pct_upper_var_bound': iid_minimum,
               'iid_assumption_used_for_these_books': False, 'var_or_es_estimate_produced': False,
               'cross_gap_windows_allowed': False, 'cash_event_variants_count_twice_in_date_support': False,
               'checks': {'prior_handpicked_policy_windows_exact': check_anchors(outcomes),
                          'rational_terminal_loss_and_threshold_rows': len(outcomes),
                          'calendar_no_missing_marks_and_independent_disjoint_count': True,
                          'all_cash_and_nav_identity_checks_passed': True},
               'tapes': rolling, 'inputs': [receipt(path) for path in (LONG, LONG_PROTOCOL, YEAR, ANCHORS, SETTINGS, CALENDAR)],
               'code': receipt(Path(__file__))}
    return summary, outcomes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with localcontext() as context:
        context.prec = 50
        summary, outcomes = run()
    data = StringIO()
    writer = csv.DictWriter(data, fieldnames=list(outcomes[0]), lineterminator='\n')
    writer.writeheader()
    # Keep exact persisted account values, use twelve places for display-only ratios; threshold flags are exact.
    for row in outcomes:
        writer.writerow({field: format(value, '.12f') if field.endswith('_fraction') else value
                         for field, value in row.items()})
    tables = {'summary.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n', 'windows.csv': data.getvalue()}
    for name, contents in tables.items():
        path = OUT / name
        if args.check:
            assert path.read_bytes() == contents.encode(), path
        else:
            path.write_bytes(contents.encode())
    print(f"{len(outcomes)} policy/convention windows, {summary['unique_historical_date_windows']} historical date windows, "
          f"{summary['maximum_calendar_disjoint_windows']} disjoint; {summary['checks']['prior_handpicked_policy_windows_exact']} anchor checks")


if __name__ == '__main__':
    main()
