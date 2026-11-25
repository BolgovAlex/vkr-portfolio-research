"""Verify the eight dated books from captured orders, positions and account values."""

import argparse
import csv
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
NAV = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
AON_IDS = {'CUSIP.G0408V102', 'CUSIP.G0403H108'}


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == '.gz' else raw)


def sessions(first, last):
    path = ROOT / 'data/long_history/market/sessions.csv'
    with path.open(newline='') as handle:
        rows = [row['date'] for row in csv.DictReader(handle) if first <= row['date'] <= last]
    assert len(rows) == 253 and sorted(set(rows)) == rows
    return rows


def verify_case(trace, metrics, calendar, fee_bps):
    daily = trace['daily_common']
    assert [row['date'] for row in daily] == calendar
    assert trace['stop'] is None and metrics['complete'] and trace['reconciled_marks'] == len(daily)
    values = []
    for row in daily:
        value = Fraction(row['nav_usd'])
        assert value > 0 and all(Fraction(row[field]) >= 0 for field in NAV)
        assert abs(value - sum(Fraction(row[field]) for field in NAV)) < Fraction('1e-24')
        values.append(value)
    peak, drawdown, peak_day, drawdown_days = values[0], Fraction(0), calendar[0], None
    for day, value in zip(calendar, values, strict=True):
        if value > peak:
            peak, peak_day = value, day
        drop = 1 - value / peak
        if drop > drawdown:
            drawdown, drawdown_days = drop, (peak_day, day)
    orders = {}
    for signal, batch in trace['orders_common']:
        day = trace['decisions'][signal]['after_trade']['execution_session']
        assert day == calendar[calendar.index(signal) + 1]
        for key, units, limit in batch:
            assert (day, key) not in orders
            orders[day, key] = Fraction(units), Fraction(limit)
    fees, used = Fraction(0), set()
    for day, key, amount, close, fee in trace['fills_common']:
        quantity, price, commission = map(Fraction, (amount, close, fee))
        assert (day, key) not in used
        used.add((day, key))
        requested, limit = orders[day, key]
        assert requested == quantity != 0
        assert (price <= limit) if quantity > 0 else (price >= limit)
        assert commission == abs(quantity) * price * fee_bps / 10_000
        fees += commission
    assert not any(key in AON_IDS for _, key in used)
    for decision in trace['decisions'].values():
        assert AON_IDS.isdisjoint(decision['signal_positions'])
        assert AON_IDS.isdisjoint(decision['after_trade']['positions'])
    rejected = sum(metrics['refusals'].values())
    assert len(orders) - len(used) == rejected
    assert fees == Fraction(metrics['fees_usd']) and len(used) == metrics['fills']
    assert values[-1] == Fraction(metrics['terminal_nav_usd']) and values[0] == 100_000
    assert values[0] - values[-1] == Fraction(metrics['terminal_loss_usd'])
    assert abs(drawdown - Fraction(metrics['maximum_drawdown'])) < Fraction('1e-37')
    return {
        'close_marks': len(daily), 'orders': len(orders), 'fills': len(used),
        'rejected_orders': rejected, 'terminal_nav_usd': metrics['terminal_nav_usd'],
        'terminal_loss_usd': metrics['terminal_loss_usd'], 'fees_usd': metrics['fees_usd'],
        'maximum_drawdown': metrics['maximum_drawdown'], 'peak_and_trough': drawdown_days,
        'maximum_loss_from_initial_fraction': float(1 - min(values) / values[0]),
        'after_trade_fixed_target_failed_dates': metrics['after_trade_fixed_target_failed_dates'],
    }


def run():
    plan = read(HERE / 'protocol.json')
    calendar = sessions(plan['first_signal'], plan['last_session'])
    result = {'calendar': [calendar[0], calendar[-1]], 'close_marks_per_account': len(calendar),
              'accounts': {}, 'pvh_sensitivity': {}, 'archive_sha256': {}}
    draw_receipts = {}
    cutoff = min(plan['pvh_ex_dates'])
    for profile in plan['profiles']:
        books = []
        for pvh in plan['pvh_ex_dates']:
            path = HERE / f'{profile}_{pvh}.json.gz'
            archive = read(path)
            assert archive['protocol'] == plan and archive['profile'] == profile and archive['pvh_ex_date'] == pvh
            assert archive['common_marks'] == len(calendar)
            result['archive_sha256'][path.name] = sha256(path.read_bytes()).hexdigest()
            for method in plan['methods']:
                row = archive['branches'][method]
                trace = row['trace']
                draws = {day: decision['selection_draws_sha256'] for day, decision in trace['decisions'].items()}
                assert len(draws) == 12
                assert draws == draw_receipts.setdefault(method, draws)
                result['accounts'][f'{profile}/{pvh}/{method}'] = verify_case(
                    trace, row['metrics'], calendar, Fraction(plan['commission_bps_per_side']))
            books.append(archive)
        for policy in plan['methods']:
            a, b = (item['branches'][policy]['trace'] for item in books)
            for field in ('daily_common', 'orders_common', 'fills_common'):
                def day(row):
                    return row['date'] if field == 'daily_common' else row[0]

                assert [row for row in a[field] if day(row) < cutoff] == [row for row in b[field] if day(row) < cutoff]
            result['pvh_sensitivity'][f'{profile}/{policy}'] = {
                field: a[field] == b[field] for field in ('daily_common', 'orders_common', 'fills_common')
            }
    result['joint_selection_draws_match_across_profiles_and_pvh'] = draw_receipts['kelly'] == draw_receipts['markowitz']
    result['aon_redomiciliation_did_not_touch_the_eight_books'] = True
    result['total_marks'] = sum(row['close_marks'] for row in result['accounts'].values())
    result['total_fills'] = sum(row['fills'] for row in result['accounts'].values())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    out = HERE / 'verification.json'
    output = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert out.read_text(encoding='utf-8') == output
    else:
        out.write_text(output, encoding='utf-8')
    print(result['total_marks'], result['total_fills'], result['pvh_sensitivity'])


if __name__ == '__main__':
    main()
