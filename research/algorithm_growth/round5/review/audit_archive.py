"""Independently audit cash clocks and locked economic holdings in the M03 control archive."""

import argparse
from collections import defaultdict
import csv
import gzip
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path

D = Decimal
FEE = D('0.0003')
PFE = 'CUSIP.717081103'
VTRS = 'CUSIP.92556V106'
ROL = 'CUSIP.775711104'
ROL_FRACTION = 'ROL-CIL-2020'
MET = 'CUSIP.59156R108'
BHF_LOCKED = 'CUSIP.10922N103:MET-2017-08-07-LOCKED'
LOCKED = {VTRS, ROL_FRACTION, BHF_LOCKED}
PRE_TRADE_SIGNAL = {'2017-08-07': '2017-07-31', '2020-11-17': '2020-10-30', '2020-12-11': '2020-11-30'}


def settlement_dates(path):
    with path.open(newline='') as f:
        return {row['trade_date']: row['candidate_first_open_with_proceeds'] for row in csv.DictReader(f)}


def positions_on_month_begin(book, date, issue):
    signal = PRE_TRADE_SIGNAL[date]
    return D(book['decisions'].get(signal, {}).get('after_trade', {}).get('positions', {}).get(issue, '0'))


def verify_rights(book, session, row):
    keys = set(row.get('locked_economic_units', {}))
    expected = {}
    if '2017-08-07' <= session < '2020-01-01':
        entitlement = positions_on_month_begin(book, '2017-08-07', MET) / 11
        if entitlement:
            expected[BHF_LOCKED] = entitlement
    if session >= '2020-11-17':
        entitlement = positions_on_month_begin(book, '2020-11-17', PFE) * D('0.124079')
        if entitlement:
            expected[VTRS] = entitlement
    if session >= '2020-12-11':
        rolled = positions_on_month_begin(book, '2020-12-11', ROL) * D('1.5')
        fraction = rolled % 1
        if fraction:
            expected[ROL_FRACTION] = fraction
    assert keys == set(expected), (session, keys, expected)
    for issue, expected_units in expected.items():
        actual = D(row['locked_economic_units'][issue])
        whole = D(row['locked_whole_units'][issue])
        fraction = D(row['locked_fractional_units'][issue])
        assert actual == expected_units == whole + fraction
        assert 0 <= fraction < 1 and whole == whole.to_integral_value()
    assert (D(row.get('locked_economic_value_usd', '0')) > 0) == bool(expected)
    if session == '2020-11-17' and VTRS in expected:
        assert D(row['locked_economic_value_usd']) == expected[VTRS] * D('16.34')
    if session == '2017-08-07' and BHF_LOCKED in expected:
        assert D(row['locked_economic_value_usd']) == expected[BHF_LOCKED] * D('61.72')
    if session == '2020-12-11' and ROL_FRACTION in expected and len(expected) == 1:
        assert D(row['locked_economic_value_usd']) == expected[ROL_FRACTION] * D('36.67')


def audit(book, settlements):
    orders = {day: {issue: (D(units), D(limit)) for issue, units, limit in batch}
              for day, batch in book['orders_common']}
    trade_orders = {v['after_trade']['execution_session']: orders[day]
                    for day, v in book['decisions'].items()}
    fills = defaultdict(list)
    for session, issue, units, price, fee in book['fills_common']:
        fills[session].append((issue, D(units), D(price), D(fee)))
    immutable_cash = D(book['daily_common'][0]['settled_cash_usd'])
    previous_claim = D(0)
    paid_total, claims_added = D(0), D(0)
    pending = defaultdict(D)
    buy_fill_count, sale_fill_count, payment_days, claim_days = 0, 0, 0, 0
    for row in book['daily_common']:
        session = row['date']
        reported_cash, unsettled, receivable, marked, nav = map(
            D, [row[k] for k in ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd',
                                 'marked_positions_usd', 'nav_usd')])
        assert abs(reported_cash + unsettled + receivable + marked - nav) <= D('1e-42')
        earmarked_fills = trade_orders.get(session, {})
        assert not LOCKED.intersection(earmarked_fills)
        immutable_cash += pending.pop(session, D(0))
        for issue, units, price, fee in fills.get(session, ()):
            assert issue not in LOCKED
            announced_units, limit = earmarked_fills[issue]
            assert units == announced_units and fee == abs(units) * price * FEE
            if units > 0:
                assert price <= limit
                spend = units * price + fee
                assert spend <= immutable_cash
                immutable_cash -= spend
                buy_fill_count += 1
            else:
                assert 0 < limit <= price
                available_date = settlements[session]
                assert available_date > session
                pending[available_date] += -units * price - fee
                sale_fill_count += 1
        assert unsettled == sum(pending.values())
        paid = reported_cash - immutable_cash
        new_claims = receivable - previous_claim + paid
        assert paid >= 0 and new_claims >= 0
        paid_total += paid
        claims_added += new_claims
        payment_days += int(paid > 0)
        claim_days += int(new_claims > 0)
        immutable_cash = reported_cash
        previous_claim = receivable
        verify_rights(book, session, row)
    assert sale_fill_count + buy_fill_count == len(book['fills_common'])
    if 'accounting_full_own_trace' in book:
        assert paid_total == D(book['accounting_full_own_trace']['gross_distributions_usd'])
    return {'marks': len(book['daily_common']), 'packets': len(orders), 'buy_fills': buy_fill_count,
            'sell_fills': sale_fill_count, 'cash_payment_days': payment_days, 'new_claim_days': claim_days,
            'paid_distributions_usd': str(paid_total), 'claims_booked_usd': str(claims_added),
            'terminal_nav_usd': str(nav), 'ending_locked_units': row.get('locked_economic_units', {})}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--archive', type=Path, required=True)
    cli.add_argument('--holding-edition', type=Path)
    cli.add_argument('--calendars', type=Path, required=True)
    cli.add_argument('--output', type=Path)
    cli.add_argument('--check', action='store_true')
    args = cli.parse_args()
    game = json.loads(gzip.decompress(args.archive.read_bytes()))
    due = settlement_dates(args.calendars)
    with localcontext() as money:
        money.prec = 40
        outcomes = {pvh: {method: audit(book, due) for method, book in case['methods'].items()}
                    for pvh, case in game['pvh_cases'].items()}
        holding = None
        if args.holding_edition:
            money.prec = 50
            archive = json.loads(gzip.decompress(args.holding_edition.read_bytes()))
            holding = {method: audit(book, due) for method, book in archive['methods'].items()}
    receipt = {'archive_sha256': sha256(args.archive.read_bytes()).hexdigest(),
               'settlement_sha256': sha256(args.calendars.read_bytes()).hexdigest(),
               'archive': outcomes}
    if holding is not None:
        receipt['holding_edition_sha256'] = sha256(args.holding_edition.read_bytes()).hexdigest()
        receipt['holding_edition'] = holding
    payload = json.dumps(receipt, indent=2) + '\n'
    if args.check:
        assert args.output.read_text() == payload
    elif args.output:
        args.output.write_text(payload)
    else:
        print(payload, end='')


if __name__ == '__main__':
    main()
