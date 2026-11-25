"""Audit H36 sleeve costs and H40 settled-cash carry on archived fills."""

import argparse
import csv
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha1, sha256
import gzip
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
METHODS = ('kelly', 'markowitz', 'equal', 'cash')
ARMS = {
    'kelly': ('kelly',) * 4,
    'markowitz': ('markowitz',) * 4,
    'equal': ('equal',) * 4,
    'cash': ('cash',) * 4,
    'k25_m75': ('kelly', 'markowitz', 'markowitz', 'markowitz'),
    'k50_m50': ('kelly', 'kelly', 'markowitz', 'markowitz'),
    'k75_m25': ('kelly', 'kelly', 'kelly', 'markowitz'),
    'k50_cash50': ('kelly', 'kelly', 'cash', 'cash'),
    'm50_cash50': ('markowitz', 'markowitz', 'cash', 'cash'),
}
ZERO = D(0)
EXPECTED_BLOBS = {'holding_edition.json.gz': '2536817d15f00f19212bfc91e324b514f2df04bf',
                  'year_end.json.gz': '1f4ad41f6aa05e52982c977af7daeae1515d3edf',
                  'trade_dates.csv': '3d60b781ac4cfbe1641fd487f822854a49360511'}


def get_blob(path):
    body = path.read_bytes()
    observed = sha1(f'blob {len(body)}\0'.encode() + body).hexdigest()
    assert observed == EXPECTED_BLOBS[path.name], (path, observed)
    return body


def read_csv(path):
    with path.open(newline='') as handle:
        return list(csv.DictReader(handle))


def trade_fees(method, settlement):
    buy_spend_fee = defaultdict(lambda: ZERO)
    earned_sale_fee = defaultdict(lambda: ZERO)
    daily_trade_fee = defaultdict(lambda: ZERO)
    paid_sale_fee = defaultdict(lambda: ZERO)
    unsettled_delta = defaultdict(lambda: ZERO)
    rates = set()
    for day, _key, qty, price, fee in method['fills_common']:
        q, p, c = D(qty), D(price), D(fee)
        assert q and p > 0 and c >= 0
        rates.add(c / abs(q * p))
        daily_trade_fee[day] += c
        if q > 0:
            buy_spend_fee[day] += c
        else:
            credited = settlement[day]
            earned_sale_fee[day] += c
            paid_sale_fee[credited] += c
            sale_proceeds = -q * p - c
            unsettled_delta[day] += sale_proceeds
            unsettled_delta[credited] -= sale_proceeds
    return buy_spend_fee, earned_sale_fee, daily_trade_fee, paid_sale_fee, unsettled_delta, sorted(rates)


def adjusted_book(method, settlement, multiplier):
    buy, sales, fee, sales_paid, unsettled_delta, rates = trade_fees(method, settlement)
    pending_original, extra_total, extra_cash, extra_receivable = ZERO, ZERO, ZERO, ZERO
    out = []
    for row in method['daily_common']:
        day = row['date']
        nav, available, pending = [D(row[name]) for name in ('nav_usd', 'settled_cash_usd', 'unsettled_sales_usd')]
        components = available + pending + D(row['dividend_receivables_usd']) + D(row['marked_positions_usd'])
        assert nav > 0 and available >= 0 and abs(components - nav) <= D('1e-18')
        pending_original += unsettled_delta[day]
        assert abs(pending_original - pending) <= D('1e-18'), (day, pending_original, pending)
        extra_total += (multiplier - 1) * fee[day]
        extra_cash += (multiplier - 1) * (buy[day] + sales_paid[day])
        extra_receivable += (multiplier - 1) * (sales[day] - sales_paid[day])
        assert extra_total == extra_cash + extra_receivable
        assert pending >= extra_receivable
        out.append({'date': day, 'nav': nav - extra_total, 'cash': available - extra_cash,
                    'total_added_cost': extra_total, 'total_day_fee': multiplier * fee[day]})
    dates = [row['date'] for row in out]
    assert dates == sorted(set(dates))
    assert out[0]['nav'] == D(100000)
    return out, rates


def nav_metrics(values):
    assert len(values) > 1 and min(values) > 0
    peak, max_dd = values[0], ZERO
    for value in values:
        peak = max(value, peak)
        max_dd = max(max_dd, 1 - value / peak)
    ending, starting = values[-1], values[0]
    s = len(values) - 1
    return {'starting_nav_usd': starting, 'ending_nav_usd': ending, 'net_pnl_usd': ending - starting,
            'simple_change': ending / starting - 1, 'annual_log_growth': (ending / starting).ln() * D(252) / s,
            'max_drawdown': max_dd}


def walk_arms(book, start, end):
    result = {}
    for name, sleeves in ARMS.items():
        nav = [sum((book[sleeve][i]['nav'] for sleeve in sleeves), ZERO) for i in range(start, end + 1)]
        # Require each sleeve to remain solvent on the whole inherited prefix.
        min_liquid = min(book[sleeve][i]['cash'] for sleeve in sleeves for i in range(end + 1))
        day_fees = [sum((book[sleeve][i]['total_day_fee'] for sleeve in sleeves), ZERO)
                    for i in range(start + 1, end + 1)]
        first_fee = next((value for value in day_fees if value), ZERO)
        result[name] = {**nav_metrics(nav), 'fee_at_fills_in_interval_usd': sum(day_fees, ZERO),
                        'fee_on_first_execution_session_usd': first_fee,
                        'min_single_sleeve_settled_cash_in_prefix_usd': min_liquid,
                        'passes_settled_cash_at_close_screen': min_liquid >= 0}
    return result


def h36(methods, settlement):
    raw_dates = [row['date'] for row in methods['cash']['daily_common']]
    assert all([row['date'] for row in methods[k]['daily_common']] == raw_dates for k in METHODS)
    middle = len(raw_dates) // 2
    ranges = [(0, middle), (middle, len(raw_dates) - 1)] if len(raw_dates) == 503 else [(0, len(raw_dates) - 1)]
    results = {}
    for factor in (1, 2, 5):
        fee_books = {method: adjusted_book(methods[method], settlement, factor) for method in METHODS}
        adjusted = {method: bundle[0] for method, bundle in fee_books.items()}
        results[str(factor)] = {
            'native_fee_rates': {method: bundle[1] for method, bundle in fee_books.items()},
            'intervals': [{'start': raw_dates[begin], 'end': raw_dates[end], 'return_sessions': end - begin,
                           'arms': walk_arms(adjusted, begin, end)} for begin, end in ranges]}
    return results


def summarize_regret(intervals):
    names = list(intervals[0]['arms'])
    assert all(set(item['arms']) == set(names) for item in intervals)
    extrema = {}
    for key, controls in [('pure_k_m', METHODS[:2]), ('pure_k_m_e_c', METHODS)]:
        risks = {name: [] for name in names}
        leaders = []
        cash_feasible = all(interval['arms'][arm]['passes_settled_cash_at_close_screen']
                            for interval in intervals for arm in (*controls, 'k50_m50'))
        for interval in intervals:
            candidate = interval['arms']
            winner = max(controls, key=lambda c: candidate[c]['annual_log_growth'])
            leaders.append(winner)
            best = candidate[winner]['annual_log_growth']
            for arm in names:
                risks[arm].append(best - candidate[arm]['annual_log_growth'])
        max_regret = {arm: max(values) for arm, values in risks.items()}
        best_pure = min(max_regret[name] for name in controls)
        extrema[key] = {'reference_winners': leaders, 'worst_annual_log_regret': max_regret,
                        'all_primary_compared_books_funded_at_closes': cash_feasible,
                        'twenty_percent_regret_improvement_against_best_worst_pure_control':
                        bool(cash_feasible and best_pure > 0 and max_regret['k50_m50'] <= D('.8') * best_pure)}
    return extrema


def lag_month(day, count=2):
    month_idx = day.year * 12 + day.month - 1 - count
    year, month = divmod(month_idx, 12)
    return date(year, month + 1, 1).isoformat()


def h40(methods, quoted):
    records = {}
    spreads = (0, 25, 100)
    for method in METHODS:
        rows = methods[method]['daily_common']
        first = date.fromisoformat(rows[0]['date'])
        last = date.fromisoformat(rows[-1]['date'])
        accrued = {spread: ZERO for spread in spreads}
        inappropriate_extra_accrued = dict(accrued)
        days_cash, days_unavailable, calendar_days = ZERO, ZERO, 0
        navs = {spread: [D(rows[0]['nav_usd'])] for spread in spreads}
        for left, right in zip(rows[:-1], rows[1:]):
            left_date = date.fromisoformat(left['date'])
            n = (date.fromisoformat(right['date']) - left_date).days
            assert n > 0
            old_cash = D(left['settled_cash_usd'])
            unavailable = D(left['unsettled_sales_usd']) + D(left['dividend_receivables_usd'])
            assert old_cash >= 0 and unavailable >= 0
            days_cash += old_cash * n
            days_unavailable += unavailable * n
            calendar_days += n
            step = [quoted[lag_month(left_date + timedelta(days=i))] / 100 for i in range(n)]
            for spread in spreads:
                credit = sum((max(ZERO, rate - D(spread) / 10000) for rate in step), ZERO) / 365
                accrued[spread] += old_cash * credit
                inappropriate_extra_accrued[spread] += unavailable * credit
                navs[spread].append(D(right['nav_usd']) + accrued[spread])
        assert calendar_days == (last - first).days
        assert accrued[0] >= accrued[25] >= accrued[100] >= 0
        nominal_end = D(rows[-1]['nav_usd'])
        records[method] = {
            'smallest_account_unit': D(rows[0]['nav_usd']), 'calendar_days': calendar_days,
            'settled_cash_usd_calendar_days': days_cash, 'nonspendable_claims_usd_calendar_days': days_unavailable,
            'mean_settled_cash_usd': days_cash / calendar_days,
            'native_zero_credit': nav_metrics([D(row['nav_usd']) for row in rows]),
            'spread_scenarios_bps': {str(spread): {**nav_metrics(navs[spread]),
                'conditional_credit_usd': navs[spread][-1] - nominal_end,
                'upward_bias_if_crediting_nonspendable_cash_claims_usd': inappropriate_extra_accrued[spread]}
                for spread in spreads}}
    kelly, mark = (records[name] for name in METHODS[:2])
    nominal_gap = kelly['native_zero_credit']['ending_nav_usd'] - mark['native_zero_credit']['ending_nav_usd']
    exposure = (kelly['settled_cash_usd_calendar_days'] - mark['settled_cash_usd_calendar_days']) / 365
    threshold = -nominal_gap / exposure if exposure and -nominal_gap / exposure > 0 else None
    if threshold is not None:
        assert abs(nominal_gap + threshold * exposure) < D('1e-37')
    gap_by_spread = {str(spread): kelly['spread_scenarios_bps'][str(spread)]['ending_nav_usd']
                    - mark['spread_scenarios_bps'][str(spread)]['ending_nav_usd'] for spread in spreads}
    return {'books': records, 'kelly_minus_markowitz_native_terminal_usd': nominal_gap,
            'kelly_minus_markowitz_terminal_usd_by_spread_bps': gap_by_spread,
            'any_prespecified_spread_changes_ranking': any(g * nominal_gap < 0 for g in gap_by_spread.values()),
            'flat_positive_net_annual_break_even_yield': threshold,
            'terminal_gap_shift_per_one_percent_flat_net_yield_usd': exposure / 100}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--holding', type=Path, required=True)
    parser.add_argument('--technical', type=Path, required=True)
    parser.add_argument('--settlement', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    archive = json.loads(gzip.decompress(get_blob(args.technical)))['pvh_cases']
    books = {'2017_19': json.loads(gzip.decompress(get_blob(args.holding)))['methods'],
             **{f'2020_PVH_{day}': archive[day]['methods'] for day in ('2020-03-19', '2020-03-03')}}
    get_blob(args.settlement)
    settlement = {row['trade_date']: row['candidate_first_open_with_proceeds'] for row in read_csv(args.settlement)}
    quoted = {row['month']: D(row['investment_basis_percent']) for row in read_csv(HERE / 'gs3m.csv')}
    with localcontext() as context:
        context.prec = 44
        h36_dates = {key: h36(book, settlement) for key, book in books.items()}
        h36_primary = {factor: summarize_regret(h36_dates['2017_19'][factor]['intervals']
                       + h36_dates['2020_PVH_2020-03-19'][factor]['intervals']) for factor in ('1', '2', '5')}
        result = {'h36': {'three_interval_results_primary_PVH': h36_primary, 'books': h36_dates},
                  'h40': {key: h40(book, quoted) for key, book in books.items()},
                  'sha256_inputs': {p.name: sha256(p.read_bytes()).hexdigest()
                                     for p in (args.holding, args.technical, args.settlement, HERE / 'gs3m.csv',
                                               HERE / 'protocol.json', Path(__file__))}}
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n'
    out = HERE / 'result.json'
    if args.check:
        assert out.read_text() == text
        print('PASS: four independent sleeves and settled-cash credit checks')
    else:
        out.write_text(text)


if __name__ == '__main__':
    main()
