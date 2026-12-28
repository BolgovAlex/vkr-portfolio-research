"""Expand the archived development-account audits H27, H28 and H33."""

import argparse
import csv
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
import gzip
import hashlib
from itertools import product
import json
from pathlib import Path
from statistics import median, NormalDist

HERE = Path(__file__).resolve().parent
METHODS = ('equal', 'markowitz', 'kelly')
BRANCHES = ('2020-03-03', '2020-03-19')
ZERO = D(0)
ISRG = 'CUSIP.46120E602'
R2 = Path('research/completion/m03_s01_monthly_replay_r2')
REPOSITORY_FILES = {
    'year_end.json.gz': Path('research/completion/m03_wide_development/year_end.json.gz'),
    'trade_dates.csv': Path('research/stages/s04/next/trade_dates.csv'),
    **{name: R2 / name for name in ('gamma_3.json.gz', 'gamma_10.json.gz', 'isrg_basis.json', 'nasdaq_isrg_frozen.csv.gz')},
}


def read_csv(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt', newline='') as handle:
        return list(csv.DictReader(handle))


def read_json(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt') as handle:
        return json.load(handle)


def amount(row, name):
    return D(row[name])


def fill_amount(fills, positive):
    legs = [D(qty) * D(price) + D(fee) for _day, _key, qty, price, fee in fills if (D(qty) > 0) == positive]
    return sum(legs, ZERO) if positive else -sum(legs, ZERO)


def h27(book, calendar):
    rows = book['daily_common']
    row_by_date = {row['date']: index for index, row in enumerate(rows)}
    fills = defaultdict(list)
    for row in book['fills_common']:
        fills[row[0]].append(row)
    order_book = dict(book['orders_common'])
    execution_signals = {details['after_trade']['execution_session']: signal
                         for signal, details in book['decisions'].items()}
    events = []
    for stamp, day_fills in sorted(fills.items()):
        spent, sales = fill_amount(day_fills, True), fill_amount(day_fills, False)
        if spent <= 0 or sales <= 0:
            continue
        index = row_by_date[stamp]
        before, current = rows[index - 1:index + 1]
        release = calendar[stamp]['candidate_first_open_with_proceeds']
        release_ix = row_by_date.get(release)
        same_day_attributed = (amount(before, 'unsettled_sales_usd') == 0
                               and amount(current, 'unsettled_sales_usd') == sales
                               and amount(before, 'settled_cash_usd') - spent == amount(current, 'settled_cash_usd'))
        intervening_trade = (release_ix is None or any(row['date'] in fills for row in rows[index + 1:release_ix + 1]))
        attribution = (same_day_attributed and release_ix is not None and not intervening_trade
                       and all(amount(row, 'unsettled_sales_usd') == sales for row in rows[index:release_ix])
                       and amount(rows[release_ix], 'unsettled_sales_usd') == 0
                       and amount(rows[release_ix], 'settled_cash_usd') - amount(current, 'settled_cash_usd') == sales)
        filled_buy_quantities = defaultdict(lambda: ZERO)
        for _, key, qty, _price, _fee in day_fills:
            if D(qty) > 0:
                filled_buy_quantities[key] += D(qty)
        unfilled = []
        for key, qty, limit in order_book[execution_signals[stamp]]:
            target = D(qty)
            if target <= 0:
                continue
            remaining = target - filled_buy_quantities[key]
            assert remaining >= 0
            if remaining:
                unfilled.append((key, remaining, D(limit)))
        residual_limit_commitment = sum((qty * limit * D('1.0003') for _, qty, limit in unfilled), ZERO)
        event = {'execution_day': stamp,
                 'release_day': release,
                 'net_sale_proceeds_usd': sales,
                 'actual_purchase_cost_usd': spent,
                 'available_cash_after_observed_purchases_usd': amount(current, 'settled_cash_usd'),
                 'sessions_to_release': release_ix - index if release_ix is not None else None,
                 'same_day_sale_unsettled_and_not_spent_certified': same_day_attributed,
                 'exact_release_attribution_certified': attribution,
                 'buy_names_with_unfilled_quantity_at_execution': len(unfilled),
                 'remaining_submitted_buy_cost_at_limit_usd': residual_limit_commitment,
                 'entire_remaining_bundle_unfunded_on_execution_close_but_fundable_after_release': (
                     bool(unfilled) and attribution and residual_limit_commitment > amount(current, 'settled_cash_usd')
                     and residual_limit_commitment <= amount(rows[release_ix], 'settled_cash_usd'))}
        events.append(event)
    return {'events': events,
            'mixed_execution_days': len(events),
            'proceeds_confirmed_unavailable_on_execution_usd': sum((e['net_sale_proceeds_usd'] for e in events
                       if e['same_day_sale_unsettled_and_not_spent_certified']), ZERO),
            'mixed_days_with_same_day_funding_reconciled': sum(e['same_day_sale_unsettled_and_not_spent_certified'] for e in events),
            'mixed_days_with_release_reconciled': sum(e['exact_release_attribution_certified'] for e in events),
            'mixed_days_with_unfilled_buy_names': sum(e['buy_names_with_unfilled_quantity_at_execution'] > 0 for e in events),
            'mixed_days_with_remaining_buys_entirely_unfunded_then_fundable': sum(
                e['entire_remaining_bundle_unfunded_on_execution_close_but_fundable_after_release'] for e in events)}


def var95(values):
    return sorted(values)[int((D('.95') * len(values)).to_integral_value(rounding=ROUND_CEILING)) - 1]


def pinball_95(actual, predicted):
    return D('.95') * (actual - predicted) if actual >= predicted else D('.05') * (predicted - actual)


def h28(gamma, inputs, bars):
    book = read_json(inputs[f'gamma_{gamma}.json.gz'])['rerun']['methods']['markowitz']
    indexes = {stamp: i for i, (stamp, _) in enumerate(bars)}
    evaluated, marked_only_signals, unavailable_holdout = [], [], []
    for signal, stamp in book['decisions'].items():
        if signal not in indexes or list(stamp['signal_positions']) != [ISRG]:
            continue
        start = indexes[signal]
        if start < 253:
            continue
        marked_only_signals.append(signal)
        if start + 21 >= len(bars):
            unavailable_holdout.append(signal)
            continue
        past = [price for _, price in bars[start - 253:start]]
        weight = D(stamp['signal_positions'][ISRG]) * bars[start][1] / D(stamp['signal_nav_usd'])
        assert weight > 0
        losses = [1 - past[k + 21] / past[k] for k in range(len(past) - 21)]
        daily_returns = [b / a - 1 for a, b in zip(past, past[1:])]
        variance = sum((r * r for r in daily_returns[:63]), ZERO) / 63
        for r in daily_returns[63:]:
            variance = D('.94') * variance + D('.06') * r * r
        actual_loss = weight * (1 - bars[start + 21][1] / bars[start][1])
        estimates = {'empirical21': weight * var95(losses),
                     'ewma21_normal': weight * D(str(NormalDist().inv_cdf(.95))) * (21 * variance).sqrt(),
                     'zero_omission_diagnostic': ZERO}
        evaluated.append({'signal': signal,
                          'last_calibration_close': bars[start - 1][0],
                          'holdout_end_after_21_sessions': bars[start + 21][0],
                          'position_book_weight': weight,
                          'realized_loss': actual_loss,
                          'quantile_predictions': estimates,
                          'pinball_losses': {key: pinball_95(actual_loss, pred) for key, pred in estimates.items()},
                          'tail_breach': {key: actual_loss > pred for key, pred in estimates.items()}})
    assert evaluated and all(row['last_calibration_close'] < row['signal'] < row['holdout_end_after_21_sessions'] for row in evaluated)
    names = evaluated[0]['quantile_predictions']
    overlaps = sum(left['holdout_end_after_21_sessions'] > right['signal'] for left, right in zip(evaluated, evaluated[1:]))
    differences = {row['signal']: row['pinball_losses']['ewma21_normal'] - row['pinball_losses']['empirical21']
                   for row in evaluated}
    influence = {'evaluation_only': True, 'per_signal_ewma_minus_empirical': differences,
                 'mean_ewma_minus_empirical_omitting_one_signal': {
                     omit: sum((delta for signal, delta in differences.items() if signal != omit), ZERO)
                     / (len(differences) - 1) for omit in differences} if len(differences) > 1 else {}}
    return {'mark_only_possible_signals': marked_only_signals, 'unavailable_21_session_endpoints': unavailable_holdout,
            'evaluated': evaluated, 'overlapping_adjacent_outcomes': overlaps, 'post_hoc_influence': influence,
            'mean_pinball_as_portfolio_fraction': {key: sum((row['pinball_losses'][key] for row in evaluated), ZERO)
                                                   / len(evaluated) for key in names},
            'tail_breach_count': {key: sum(row['tail_breach'][key] for row in evaluated) for key in names},
            'verified_execution_permissions_added': 0}


def h33(policies):
    names = (*METHODS, 'cash')
    rows = {p: {row['date']: row for row in policies[p]['daily_common']} for p in names}
    dates = sorted(rows['cash'])
    assert all(dates == sorted(row) for row in rows.values())
    per_pair = {}
    for left, right in (('kelly', 'markowitz'), ('equal', 'cash')):
        episodes = []
        for stamp in dates:
            holdings = {}
            fixed = {}
            unit_prices = {}
            for p in (left, right):
                row = rows[p][stamp]
                units = {key: D(value) for key, value in row.get('locked_economic_units', {}).items() if D(value) != 0}
                assert len(units) <= 1, 'Cannot decompose aggregate locked mark across rights'
                locked_mark = D(row.get('locked_economic_value_usd', 0))
                assert locked_mark >= 0
                assert units or locked_mark == 0
                for key, qty in units.items():
                    price = locked_mark / qty
                    assert key not in unit_prices or price == unit_prices[key]
                    unit_prices[key] = price
                holdings[p] = units
                fixed[p] = amount(row, 'nav_usd') - locked_mark
            if not unit_prices:
                continue
            native_difference = amount(rows[left][stamp], 'nav_usd') - amount(rows[right][stamp], 'nav_usd')
            diff = {key: holdings[left].get(key, ZERO) - holdings[right].get(key, ZERO) for key in unit_prices}
            base = fixed[left] - fixed[right]
            endpoint_lows_highs = {}
            for multiplier in (1, 2):
                marked_terms = [diff[key] * mark * multiplier for key, mark in unit_prices.items()]
                bounds = [base + sum((min(ZERO, value) for value in marked_terms), ZERO),
                          base + sum((max(ZERO, value) for value in marked_terms), ZERO)]
                vertices = [base + sum(point, ZERO) for point in product(*[(ZERO, value) for value in marked_terms])]
                assert bounds == [min(vertices), max(vertices)]
                assert bounds[0] <= native_difference <= bounds[1]
                endpoint_lows_highs[str(multiplier)] = bounds
            episodes.append({'session': stamp, 'common_unit_mark_usd': unit_prices, 'pair_right_units_difference': diff,
                             'native_NAV_difference_usd': native_difference, 'pair_difference_stress_bounds_usd': endpoint_lows_highs})
        summaries = {}
        for k in ('1', '2'):
            ranges = [row['pair_difference_stress_bounds_usd'][k] for row in episodes]
            widths = [high - low for low, high in ranges]
            summaries[k] = {'daily_pairs_with_sign_reversal_possible': sum(low < 0 < high for low, high in ranges),
                            'max_width_usd': max(widths, default=ZERO),
                            'median_width_usd': median(widths) if widths else ZERO}
        per_pair[f'{left}_minus_{right}'] = {'sessions_with_blocked_rights': len(episodes),
                                             'episodes': episodes, 'sensitivity': summaries}
    return per_pair


def session_prices(inputs, calendar):
    basis = read_json(inputs['isrg_basis.json'])
    scale = D(basis['new_provider_to_nominal_scale'])
    assert basis['trade_keys_added'] == 0
    raw = read_csv(inputs['nasdaq_isrg_frozen.csv.gz'])
    bars = sorted((datetime.strptime(row['Date'], '%m/%d/%Y').date().isoformat(),
                   (D(row['Close'].lstrip('$')) * scale).quantize(D('.01'), rounding=ROUND_HALF_UP)) for row in raw)
    assert [stamp for stamp, _ in bars] == sorted(stamp for stamp in calendar if bars[0][0] <= stamp <= bars[-1][0])
    return bars


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--inputs', type=Path, default=HERE / 'inputs')
    source.add_argument('--repository-root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    inputs = {name: (args.repository_root / path if args.repository_root else args.inputs / name)
              for name, path in REPOSITORY_FILES.items()}
    book = read_json(inputs['year_end.json.gz'])['pvh_cases']
    calendar = {row['trade_date']: row for row in read_csv(inputs['trade_dates.csv'])}
    bars = session_prices(inputs, calendar)
    result = {'h27': {branch: {p: h27(book[branch]['methods'][p], calendar) for p in METHODS} for branch in BRANCHES},
              'h28': {str(g): h28(g, inputs, bars) for g in (3, 10)},
              'h33': {branch: h33(book[branch]['methods']) for branch in BRANCHES},
              'inputs_sha256': {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                for path in (*sorted(inputs.values(), key=lambda path: path.name), HERE / 'protocol.json', Path(__file__))}}
    text = json.dumps(result, indent=2, ensure_ascii=False, default=str) + '\n'
    output = HERE / 'result.json'
    if args.check:
        assert output.read_text() == text
        print('All archived account expansion checks pass')
    else:
        output.write_text(text)


if __name__ == '__main__':
    main()
