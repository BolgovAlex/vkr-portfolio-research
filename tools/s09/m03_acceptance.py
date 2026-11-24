"""Verify coverage, actual orders, fills and balances for the M03 acceptance artifacts."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal as D
import gzip
import json
from pathlib import Path

from tools.s09 import m03_avgo_identity as avgo
from tools.s09 import m03_long_common as long
from tools.s09 import m03_wide_development as wide
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


LONG = long.OUT / 'holding_edition.json.gz'
YEAR = wide.OUT / 'year_end.json.gz'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
OUT = long.OUT / 'acceptance.json'


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def check_accounts(methods, dates, next_session):
    result = {}
    for name, row in methods.items():
        cash = row['daily_common']
        costs = D(0)
        traded = D(0)
        orders = {(next_session[day], key): (D(quantity), D(limit)) for day, batch in row['orders_common']
                  for key, quantity, limit in batch}
        assert row['stop'] is None and [mark['date'] for mark in cash] == dates
        assert D(row['accounting_full_own_trace']['maximum_nav_error_usd']) < D('1e-22')
        for mark in cash:
            cash_available, other, claims, positions = (D(mark[key]) for key in (
                'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd'))
            nav = D(mark['nav_usd'])
            assert nav > 0 and min(cash_available, other, claims, positions) >= 0
            assert abs(nav - (cash_available + other + claims + positions)) < D('1e-22')
            assert 0 <= D(mark.get('locked_economic_value_usd', '0')) <= positions
        for when, key, quantity, price, cost in row['fills_common']:
            qty, px, fee = D(quantity), D(price), D(cost)
            declared, limit = orders[when, key]
            assert qty == declared == int(qty) and qty != 0 and px > 0
            assert px <= limit if qty > 0 else px >= limit
            notional = abs(qty * px)
            assert fee == notional * D('.0003')
            costs += fee
            traded += notional
        assert D(row['fees_on_common_dates_usd']) == costs
        assert row['fills_on_common_dates'] == len(row['fills_common'])
        assert D(row['nav_on_common_last_mark_usd']) == D(cash[-1]['nav_usd'])
        decisions = row['decisions']
        risk_flags = [day for day, decision in decisions.items()
                      if decision.get('after_trade', {}).get('fixed_target_passed') is False]
        result[name] = {'first_mark': dates[0], 'last_mark': dates[-1], 'marks': len(dates),
                        'terminal_nav_usd': row['nav_on_common_last_mark_usd'],
                        'fills': len(row['fills_common']), 'traded_notional_usd': str(traded),
                        'commissions_usd': str(costs), 'max_drawdown': str(max(D(mark['drawdown']) for mark in cash)),
                        'independent_nav_difference_usd': row['accounting_full_own_trace']['maximum_nav_error_usd'],
                        'risk_unverified_or_exceeded_at_execution_signals': risk_flags}
    return result


def run():
    with CALENDAR.open(newline='') as stream:
        calendar = [row['date'] for row in csv.DictReader(stream)]
    successor = dict(zip(calendar, calendar[1:]))
    years, historical = read(YEAR), read(LONG)
    assert years['prior_2020_prefix_exact'] and len(years['pvh_cases']) == 2
    years_stats = {}
    for label, case in years['pvh_cases'].items():
        dates = [day for day in calendar if case['first_session'] <= day <= case['last_common_session']]
        assert case['last_common_session'] == '2020-12-31'
        assert len(dates) == case['common_marks'] == case['ablation_marks'] == 254
        years_stats[label] = check_accounts(case['methods'], dates, successor)
    assert all(value == next(iter(years_stats.values())) for value in years_stats.values())
    dates = [day for day in calendar if historical['first_common_mark'] <= day <= historical['last_common_mark']]
    assert len(dates) == historical['common_marks'] == historical['ablation_common_marks']
    intervals = historical['completed_months_schedule']
    assert historical['last_common_mark'] == '2019-04-01' and len(intervals) == historical['completed_common_months'] == 24
    assert intervals[0][0] == '2017-04-03' and intervals[-1][1] == '2019-04-01'
    assert all(first[1] == second[0] for first, second in zip(intervals, intervals[1:]))
    assert all(left in dates and right in dates and left < right for left, right in intervals)
    assert min(row['candidates_price_only'] for row in historical['coverage'].values()) >= 200
    assert historical['causality']['orders_unchanged'] and historical['causality']['prior_nav_unchanged']
    assert historical['causality']['original_execution_eliminated']
    assert historical['previous_holding_edition_common_prefix_verified'] == '2017-11-01'
    histories = check_accounts(historical['methods'], dates, successor)
    for case in historical['avgo_dated_legal_trace'].values():
        for when, key, *_ in case['orders_by_dated_legal_cusip'] + case['fills_by_dated_legal_cusip']:
            assert key == avgo.legal_sid(date.fromisoformat(when), avgo.OLD)
    for role in ('cash', 'markowitz', 'kelly', 'equal', 'markowitz_quarterly'):
        assert role in histories
    return {'status': 'accepted_for_development', 'completed_common_months': len(intervals),
            'same_policy_calendar_and_execution': True,
            'minimum_signal_width': min(row['candidates_price_only'] for row in historical['coverage'].values()),
            'first_signal': historical['first_common_mark'], 'last_execution': historical['last_common_mark'],
            'development_uses_conditional_close_and_nonspendable_rights': True,
            'adaptive_annual_risk_assessment_remains_m05': True,
            'long_methods': histories, 'pvh_2020_methods': next(iter(years_stats.values())),
            'avgo_dated_legal_trace': historical['avgo_dated_legal_trace'],
            'inputs': [file_info(path) for path in (YEAR, LONG, CALENDAR, long.PROTOCOL)],
            'code': file_info(Path(__file__))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    if args.check:
        assert load_json(OUT) == result
    else:
        save_json(OUT, result)
    print(result['status'], result['completed_common_months'], result['last_execution'])


if __name__ == '__main__':
    main()
