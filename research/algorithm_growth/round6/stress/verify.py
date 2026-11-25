"""Independently reconcile H54 limits, annual observations and shared denial invariants."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path


TERMINAL = '2020-12-30'
INITIAL_SIGNAL = '2019-12-31'
STARTING_NAV = D('100000')
FIELDS = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
DECIMAL_TOL = D('1e-31')


def load(path):
    value = path.read_bytes()
    return json.loads(gzip.decompress(value) if path.suffix == '.gz' else value)


def reverse_product(peak, trough):
    return (peak - trough) / peak


def audit(packet, account, forbidden, limits):
    daily = account['daily_common']
    orders = account['orders_common']
    executed = account['fills_common']
    assert daily[0]['date'] == INITIAL_SIGNAL
    assert D(daily[0]['nav_usd']) == STARTING_NAV
    clocks = [d['date'] for d in daily]
    assert clocks == sorted(set(clocks))
    assert daily[-1]['date'] == packet['last']
    assert all(row[1] for row in executed)
    assert len(executed) == len({(day, issue) for day, issue, *_ in executed})
    navs = [D(d['nav_usd']) for d in daily]
    for row, nav in zip(daily, navs, strict=True):
        assert nav == sum(D(row[key]) for key in FIELDS)
        assert min(D(row[key]) for key in FIELDS) >= 0
    assert not {(d, k) for d, k, *_ in executed} & forbidden
    trades = {day: next(d for d in clocks if d > day)
              for day, _ in orders if any(d > day for d in clocks)}
    proposed = {(trades[day], issue): (D(shares), D(limit))
                for day, requests in orders if day in trades for issue, shares, limit in requests}
    fee, volume = D(0), D(0)
    for day, iid, shares, price, charge in executed:
        units, quote, commission = D(shares), D(price), D(charge)
        requested, limit = proposed[(day, iid)]
        assert units * requested > 0 and abs(units) <= abs(requested)
        assert (quote <= limit) if units > 0 else (quote >= limit)
        fee += commission
        volume += abs(units) * quote
        assert commission == abs(units) * quote * D('.0003')
    assert D(packet['fee_usd']) == fee
    assert D(packet['turnover_usd']) == volume
    assert packet['fills'] == len(executed)
    assert packet['marks'] == len(daily)
    assert D(packet['worst_loss_from_opening']) == (navs[0] - min(navs)) / navs[0]
    independently_observed = max(reverse_product(max(navs[:i + 1]), value) for i, value in enumerate(navs))
    assert abs(D(packet['maximum_drawdown']) - independently_observed) < DECIMAL_TOL
    if clocks[-1] == TERMINAL:
        assert len(daily) == 253
        loss = (navs[0] - navs[-1]) / navs[0]
        assert D(packet['observed_term_loss']) == loss
        assert D(packet['terminal_nav_usd']) == navs[-1]
        assert packet['observed_term_breach'] == (loss > limits)
    else:
        assert packet['terminal_nav_usd'] is None
        assert packet['observed_term_breach'] is None
    return len(daily), len(executed)


def run(result_path, protocol_path):
    r, plan = load(result_path), load(protocol_path)
    assert r['study'] == plan['id']
    expected_tags = {f'{profile}/{method}' for profile in plan['profiles'] for method in plan['methods']}
    assert set(r['outcomes']) == expected_tags == set(r['traces'])
    totals = {'profiles_methods': len(expected_tags), 'arms': 0, 'marks': 0, 'fills': 0, 'annual_arms': 0}
    for tag, reports in r['outcomes'].items():
        assert set(reports) == set(plan['scenarios'])
        books = r['traces'][tag]
        expected_limit = D('.25') if tag.startswith('moderate') else D('.10')
        prior = books['original']
        for case, evidence in reports.items():
            current = books[case]
            denied = {tuple(row) for row in r['setup'][case]['denied_rows']}
            assert {day for day, _ in denied} == set(r['setup'][case]['selected_execution_dates'])
            if case == 'consecutive_issue_denial':
                salt = plan['scenarios'][case]['salt']
                for _, issue in denied:
                    h = sha256((salt + ':' + issue).encode()).hexdigest()
                    assert int(h, 16) % 5 == 0
                assert len({day for day, _ in denied}) == 2
            if case in ('first_close', 'midyear_close'):
                first = min(day for day, _ in denied)
                assert not any(d == first for d, *_ in current['fills_common'])
            if case == 'first_close':
                first = min(day for day, _ in denied)
                next_signal = next(day for day, _ in current['orders_common'] if day > first)
                for row in current['daily_common']:
                    if row['date'] > next_signal:
                        break
                    assert D(row['nav_usd']) == STARTING_NAV
                    assert D(row['settled_cash_usd']) == STARTING_NAV
            if denied:
                boundary = min(day for day, _ in denied)
                fields = {'daily_common': lambda x: x['date'], 'orders_common': lambda x: x[0],
                          'fills_common': lambda x: x[0]}
                for f, getter in fields.items():
                    assert [x for x in current[f] if getter(x) < boundary] == [x for x in prior[f] if getter(x) < boundary]
                affected = evidence['first_affected']
                if affected is not None:
                    assert affected['date'] == boundary
                    last_batch = max((row for row in current['orders_common'] if row[0] < boundary),
                                     key=lambda row: row[0])[1]
                    sizes = [D(qty) for key, qty, _ in last_batch if (boundary, key) in denied]
                    foregone = [row for row in prior['fills_common'] if row[0] == boundary
                                and (row[0], row[1]) in denied]
                    assert affected['blocked_orders'] == len(sizes)
                    assert affected['blocked_buy_orders'] == sum(q > 0 for q in sizes)
                    assert affected['blocked_sell_orders'] == sum(q < 0 for q in sizes)
                    assert affected['foregone_baseline_fills'] == len(foregone)
                    assert D(affected['foregone_baseline_notional_usd']) == sum(
                        abs(D(qty)) * D(price) for _, _, qty, price, _ in foregone)
                original_end = reports['original']['terminal_nav_usd']
                alt_end = evidence['terminal_nav_usd']
                if original_end is not None and alt_end is not None:
                    assert D(alt_end) - D(original_end) == D(evidence['delta_vs_original_usd'])
            observed_marks, observed_fills = audit(evidence, current, denied, expected_limit)
            totals['arms'] += 1
            totals['marks'] += observed_marks
            totals['fills'] += observed_fills
            totals['annual_arms'] += evidence['terminal_nav_usd'] is not None
    return totals


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--result', type=Path, required=True)
    p.add_argument('--protocol', type=Path, default=Path(__file__).with_name('protocol.json'))
    args = p.parse_args()
    with localcontext() as ctx:
        ctx.prec = 40
        print(json.dumps(run(args.result, args.protocol), indent=2))


if __name__ == '__main__':
    main()
