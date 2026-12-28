"""Reproduce minimal account-mechanics diagnostics on pinned development books."""

import argparse
import csv
from datetime import datetime
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP, localcontext
import gzip
from hashlib import sha256
from itertools import product
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/algorithm_growth/preflight/accounts'
COMPLETION = ROOT / 'research/completion'
YEAR = COMPLETION / 'm03_wide_development/year_end.json.gz'
FINDINGS = YEAR.with_name('year_end_findings.json')
SETTLEMENT = ROOT / 'research/stages/s04/next/trade_dates.csv'
FIXTURE = COMPLETION / 'm05_execution_controls.json'
R2 = COMPLETION / 'm03_s01_monthly_replay_r2'
ISRG = 'CUSIP.46120E602'


def read_zip(path):
    with gzip.open(path, 'rt', encoding='utf8') as handle:
        return json.load(handle)


def read_json(path):
    return json.loads(path.read_text(encoding='utf8'))


def release_dates():
    with SETTLEMENT.open(newline='') as handle:
        return {row['trade_date']: row for row in csv.DictReader(handle)}


def sum_sale(fills):
    return sum((-D(qty) * D(mark) - D(fee) for _, _, qty, mark, fee in fills if D(qty) < 0), D(0))


def sum_buy(fills):
    return sum((D(qty) * D(mark) + D(fee) for _, _, qty, mark, fee in fills if D(qty) > 0), D(0))


def settlement_preflight(method, releases):
    per_day = {}
    for fill in method['fills_common']:
        per_day.setdefault(fill[0], []).append(fill)
    witness, fills = next((stamp, per_day[stamp]) for stamp in sorted(per_day)
                          if sum_sale(per_day[stamp]) > 0 and sum_buy(per_day[stamp]) > 0)
    dates = [row['date'] for row in method['daily_common']]
    receipt = releases[witness]
    first_open = receipt['candidate_first_open_with_proceeds']
    j = dates.index(witness)
    previous, execution = method['daily_common'][j - 1:j + 1]
    assert D(previous['unsettled_sales_usd']) == 0
    net_sale = sum_sale(fills)
    buy = sum_buy(fills)
    assert D(execution['unsettled_sales_usd']) == net_sale
    assert D(previous['settled_cash_usd']) - buy == D(execution['settled_cash_usd'])
    assert all(D(row['unsettled_sales_usd']) == net_sale for row in method['daily_common'][j:dates.index(first_open)])
    released = method['daily_common'][dates.index(first_open)]
    assert D(released['unsettled_sales_usd']) == 0
    assert D(released['settled_cash_usd']) - D(execution['settled_cash_usd']) == net_sale

    fixture = read_json(FIXTURE)['cases']['plain']
    early_sale = next(fill for fill in fixture['fills'] if D(fill[2]) < 0)
    sale_day = early_sale[0]
    first_spend = releases[sale_day]['candidate_first_open_with_proceeds']
    early_signal, _count, rotation = next(item for item in fixture['orders'] if item[0] < sale_day
                                           and any(D(order[1]) < 0 for order in item[2]))
    _, early_shares_text, max_price_text = next(order for order in rotation if D(order[1]) > 0)
    target = D(fixture['orders'][-1][2][0][1])
    early_shares = D(early_shares_text)
    buy_cap = D(max_price_text)
    snapshots = {row['date']: row for row in fixture['daily']}
    early_before = D(snapshots[early_signal]['settled_cash_usd'])
    early_buy = next(fill for fill in fixture['fills'] if fill[0] == sale_day and D(fill[2]) > 0)
    quote = D(early_buy[3])
    fee_rate = D(early_buy[4]) / (D(early_buy[2]) * quote)
    per_lot = buy_cap * (1 + fee_rate)
    release_funding = early_before + sum_sale([early_sale])
    affordable_now, affordable_later = early_before // per_lot, release_funding // per_lot
    assert early_shares == affordable_now < target <= affordable_later
    comparison = {}
    ex_row, pay_row = fixture['daily'][4:6]
    dividend = D(ex_row['dividend_receivables_usd'])
    assert sale_day < ex_row['date'] < pay_row['date'] < first_spend
    assert D(pay_row['dividend_receivables_usd']) == 0
    assert D(pay_row['settled_cash_usd']) - D(ex_row['settled_cash_usd']) == dividend
    break_even = quote - dividend / (early_shares * (1 + fee_rate))
    assert 0 < break_even <= buy_cap
    assert abs(early_shares * (break_even - quote) * (1 + fee_rate) + dividend) < D('1e-38')
    for change in (D('-.05'), D(0), D('.05')):
        later = quote * (1 + change)
        assert later <= buy_cap
        now_then_later = (early_shares * quote + (target - early_shares) * later) * (1 + fee_rate)
        sell_first = target * later * (1 + fee_rate)
        delta = sell_first - now_then_later
        assert delta == early_shares * (later - quote) * (1 + fee_rate)
        assert max(now_then_later, sell_first) <= release_funding
        comparison[str(change)] = {'delayed_price_usd': later, 'all_delayed_minus_two_tranche_price_and_fee_usd': delta,
                                   'all_delayed_minus_two_tranche_cost_net_of_dividend_usd': delta + dividend}
    return {
        'archival_book': {'sale_and_buy_execution': witness, 'structured_sale_fill_count': sum(D(fill[2]) < 0 for fill in fills),
                          'structured_buy_fill_count': sum(D(fill[2]) > 0 for fill in fills),
                          'opening_available_cash_usd_from_previous_close': D(previous['settled_cash_usd']),
                          'buys_inclusive_fee_usd': buy, 'sale_net_in_nav_not_spendable_usd': net_sale,
                          'available_at_execution_close_usd': D(execution['settled_cash_usd']),
                          'calendar_standard_settlement': receipt['candidate_settlement_date'],
                          'first_open_with_funds': first_open, 'closing_cash_on_first_open_day_usd': D(released['settled_cash_usd'])},
        'fixed_target_fixture': {'sale_day': sale_day, 'first_release_open': first_spend, 'target_whole_shares': target,
                                 'reference_buy_cap_usd': buy_cap, 'affordable_sale_day_at_cap': affordable_now,
                                 'affordable_release_day_at_cap': affordable_later,
                                 'same_day_reference_quote_usd': quote, 'early_tranche_dividend_usd': dividend,
                                 'delayed_price_break_even_net_of_dividend_usd': break_even,
                                 'delayed_vs_early_then_delayed_cost_usd': comparison},
    }


def quantile(losses, confidence):
    order = sorted(losses)
    return order[int((len(order) * confidence).to_integral_value(rounding=ROUND_CEILING)) - 1]


def retained_preflight(releases):
    basis = read_json(R2 / 'isrg_basis.json')
    with gzip.open(R2 / 'nasdaq_isrg_frozen.csv.gz', 'rt', newline='') as handle:
        bars = sorted((datetime.strptime(row['Date'], '%m/%d/%Y').date().isoformat(),
                       (D(row['Close'].lstrip('$')) * D(basis['new_provider_to_nominal_scale'])).quantize(D('.01'), rounding=ROUND_HALF_UP))
                      for row in csv.DictReader(handle))
    expected_dates = [day for day in sorted(releases) if bars[0][0] <= day <= bars[-1][0]]
    assert [day for day, _ in bars] == expected_dates
    assert len(bars) == basis['nasdaq_cent_agreement_sessions']
    assert sum(day >= basis['first_missing_close'] for day, _ in bars) == basis['valuation_only_marks']
    assert bars[-1][1] == D(basis['last_added_close_usd'])
    assert basis['trade_keys_added'] == 0
    result = {}
    for gamma in (3, 10):
        method = read_zip(R2 / f'gamma_{gamma}.json.gz')['rerun']['methods']['markowitz']
        missing = [(stamp, row) for stamp, row in method['decisions'].items()
                   if ISRG in row['before_trade_risk'].get('missing_held_history', [])]
        evaluated = []
        matched_sale_refusals = 0
        for stamp, row in missing:
            later = row['after_trade']
            assert later['fixed_target_passed'] is False and later['independent_risk']['missing_held_history'] == [ISRG]
            orders = next(orders for day, orders in method['orders_common'] if day == stamp)
            assert all(D(qty) < 0 for _, qty, _ in orders) and any(key == ISRG for key, *_ in orders)
            assert not any(fill[0] == later['execution_session'] and fill[1] == ISRG for fill in method['fills_common'])
            matched_sale_refusals += 1
            past = [(day, quote) for day, quote in bars if day < stamp][-253:]
            if len(past) != 253 or set(row['signal_positions']) != {ISRG}:
                continue
            signal_quote = next((quote for day, quote in bars if day == stamp), None)
            if signal_quote is None:
                continue
            # A same-session signal close sets position size. It never enters the block calibration.
            mark = D(row['signal_positions'][ISRG]) * signal_quote
            weight = mark / D(row['signal_nav_usd'])
            assert mark == D(row['signal_nav_usd']) - D(row['settled_cash_on_signal_usd'])
            assert past[-1][0] < stamp
            losses = [weight * (1 - past[j + 21][1] / past[j][1]) for j in range(len(past) - 21)]
            evaluated.append({'signal': stamp, 'past_first_available_close': past[0][0],
                              'past_last_close_strictly_before_signal': past[-1][0], 'past_close_count': len(past),
                              'overlapping_blocks': len(losses), 'retained_weight': weight,
                              'projected_21_session_var95': quantile(losses, D('.95')),
                              'projected_21_session_worst_loss': max(losses), 'retained_90pct_stress_book_loss': weight * D('.90'),
                              'zero_weight_21_session_var95': D(0)})
        refusals = method['execution_refusals_full_trace']['no_independent_positive_volume_on_session']
        assert refusals == matched_sale_refusals == len(missing) and evaluated
        result[str(gamma)] = {'missing_history_archive_signal_count': len(missing), 'distinct_sale_refusals': matched_sale_refusals,
                              'strictly_past_mark_only_shadow_risk_count': len(evaluated),
                              'not_modelled_in_this_shadow_count': len(missing) - len(evaluated),
                              'shadow_risk': evaluated}
    return {'valuation_only_marks': basis['valuation_only_marks'], 'trade_keys_added': basis['trade_keys_added'],
            'results': result}


def rights_preflight(branch):
    findings = read_json(FINDINGS)
    old_ratio = D(findings['approximate_ratio_used'])
    exact_ratio = D(findings['later_exact_ratio'])
    vtrs_price = D(findings['max_vtrs_close_usd'])
    error = (old_ratio - exact_ratio) * vtrs_price
    assert error == D(findings['max_usd_error_per_original_pfe_share'])
    rounded_cash_payout_ranges = {'CUSIP.92556V106': (D(0), vtrs_price), 'ROL-CIL-2020': (D(0), D('39.07'))}
    holdings = {}
    for method in ('equal', 'cash', 'markowitz', 'kelly'):
        row = branch[method]['daily_common'][-1]
        locked = {key: D(value) for key, value in row.get('locked_economic_units', {}).items()}
        assert set(locked) <= set(rounded_cash_payout_ranges)
        marked = D(row.get('locked_economic_value_usd', 0))
        known_nav = D(row['nav_usd']) - marked
        assert marked == sum((qty * rounded_cash_payout_ranges[key][1] for key, qty in locked.items()), D(0))
        assert known_nav + marked == sum((D(row[key]) for key in ('settled_cash_usd', 'unsettled_sales_usd',
                                                                  'dividend_receivables_usd', 'marked_positions_usd')), D(0))
        holdings[method] = {'locked_units': locked, 'available_cash_unchanged_usd': D(row['settled_cash_usd']),
                            'booked_nav_usd': D(row['nav_usd']), 'nav_without_right_value_usd': known_nav,
                            'conditional_nav_bounds_usd': [known_nav, known_nav + marked]}
    entitled_shares = findings['scenarios']['2020-03-03']['methods']['equal']['pfe_shares_entitled']
    assert holdings['equal']['locked_units']['CUSIP.92556V106'] == entitled_shares * old_ratio
    scenarios = [dict(zip(rounded_cash_payout_ranges, values)) for values in product(*rounded_cash_payout_ranges.values())]
    comparisons = {}
    for left, right in (('kelly', 'markowitz'), ('equal', 'cash')):
        lhs, rhs = holdings[left], holdings[right]
        base = lhs['nav_without_right_value_usd'] - rhs['nav_without_right_value_usd']
        slope = {key: lhs['locked_units'].get(key, D(0)) - rhs['locked_units'].get(key, D(0))
                 for key in rounded_cash_payout_ranges}
        deltas = [base + sum((slope[key] * value for key, value in pts.items()), D(0)) for pts in scenarios]
        low, high = min(deltas), max(deltas)
        assert high - low == sum((abs(slope[key]) * (bounds[1] - bounds[0]) for key, bounds in rounded_cash_payout_ranges.items()), D(0))
        comparisons[f'{left}_minus_{right}'] = {'conditional_difference_usd': [low, high],
                                                'strict_ranking_reversal_possible': low < 0 < high, 'tie_possible': low <= 0 <= high}
    return {'last_common_session': '2020-12-31', 'conditional_payout_ranges_per_right_usd': rounded_cash_payout_ranges,
            'entitled_pfe_shares': entitled_shares, 'vtrs_terminal_abs_mark_error_from_ratio_usd': error * entitled_shares,
            'portfolios': holdings, 'paired_bounds': comparisons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    branch = read_zip(YEAR)['pvh_cases']['2020-03-03']['methods']
    referenced = (YEAR, FINDINGS, SETTLEMENT, FIXTURE, R2 / 'isrg_basis.json', R2 / 'nasdaq_isrg_frozen.csv.gz',
                  R2 / 'gamma_3.json.gz', R2 / 'gamma_10.json.gz', OUT / 'protocol.json', Path(__file__))
    releases = release_dates()
    with localcontext() as context:
        context.prec = 44
        result = {'settlement': settlement_preflight(branch['markowitz'], releases),
                  'retained': retained_preflight(releases), 'rights': rights_preflight(branch),
                  'sha256_by_input': {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in referenced}}
    body = json.dumps(result, ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    destination = OUT / 'result.json'
    if args.check:
        assert destination.read_text(encoding='utf8') == body
        print('PASS: settlement, retained-risk and rights accounting preflights')
    else:
        destination.write_text(body, encoding='utf8')


if __name__ == '__main__':
    main()
