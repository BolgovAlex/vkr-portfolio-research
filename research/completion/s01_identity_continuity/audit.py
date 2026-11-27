"""Проверка идентичности отдельных выпусков на границах замороженного S01."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_calendar_evidence.audit_calendar import read_frozen
from research.completion.s01_close_trade_probe.audit_trades import PLAN as NYSE_TRADE_PLAN
from research.completion.s01_close_trade_probe.audit_trades import check_file, scan_trades
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
CALENDAR_HASH = 'fd2edfe5a0595342e1ce103e3b4e4c6b641d0d6f40f819765cbd763caf169642'
FISERV = 'CUSIP.337738108'
WALMART = 'CUSIP.931142103'
TRANSFER_SESSIONS = {
    FISERV: ['2023-06-06', '2023-06-07', '2025-11-10', '2025-11-11'],
    WALMART: ['2025-12-08', '2025-12-09'],
}
CORPORATE_CASES = {
    'CUSIP.712704105': '2022-03-31',
    'CUSIP.264411505': '2022-09-30',
    'CUSIP.33616C100': '2023-04-28',
}
PBCT_FRACTION_SESSIONS = ['2022-03-25', '2022-03-28', '2022-03-29', '2022-03-30', '2022-03-31']


def resolve(issue, day, signal):
    listing = issue['initial']
    for event in issue['transfers']:
        if event['announced'] < signal and event['effective'] <= day:
            listing = event['listing']
    return listing


def mark(quotes, day, symbol, venue):
    row = quotes[day][symbol]
    if venue == 'XNYS' and row['cta_primary_listing_market'] == 'NYSE':
        return row['cta_primary_close_usd']
    return None


def load_quotes(targets, boundaries, extra_cta, calendar):
    quotes, receipts = {}, {}
    for day, symbols in sorted(targets.items()):
        folder = boundaries if day in calendar else extra_cta
        receipt = json.loads((folder / f'{day}.json').read_text())
        assert receipt['file'] == f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
        body = (folder / receipt['file']).read_bytes()
        assert len(body) == receipt['bytes'] and sha256(body).hexdigest() == receipt['sha256'], day
        if day in calendar:
            assert all(value == calendar[day][key] for key, value in receipt.items()), day
        outcomes, _, _, _ = parse_summary(body, symbols, date.fromisoformat(day))
        quotes[day] = {row['source_symbol']: row for row in outcomes}
        assert quotes[day].keys() == symbols, day
        receipts[day] = receipt
    return quotes, receipts


def fiserv_october_entry(raw, quotes):
    day, symbol = '2023-10-02', 'FI'
    source = raw / 'EQY_US_TAQ_NYSE_TRADES_20231002.gz'
    plan = NYSE_TRADE_PLAN['days'][day]
    check_file(source, plan['trades_bytes'], plan['trades_sha256'])
    _, _, _, prints, _, listings, statuses = scan_trades(source, {symbol})
    (trade_id, (time, sequence, price, shares)), = prints[symbol].items()
    latest = max(status for status in statuses[symbol] if status[:2] <= (time, sequence))
    assert listings[symbol] == {('1', 'N')} and latest[-1] is False
    assert price == Decimal(str(mark(quotes, day, symbol, 'XNYS')))
    return {
        'trade_date': day, 'ticker': symbol, 'trade_id': trade_id,
        'price_usd': str(price), 'shares': shares, 'time_et_source_format': time,
        'listing_venue': 'XNYS', 'latest_status_time_et_source_format': latest[0],
        'latest_status_halted': latest[-1],
        'source': {'file': source.name, 'bytes': plan['trades_bytes'], 'sha256': plan['trades_sha256']},
    }


def audit(root, boundaries, extra_cta, calendar_path, nyse_trades):
    data = calendar_path.read_bytes()
    assert sha256(data).hexdigest() == CALENDAR_HASH
    calendar = json.loads(data)
    reserved, monthly, _ = read_frozen(root)
    terminal = max(calendar['raw_cta_receipts'])
    s02 = pd.read_parquet(root / 'research/data_foundation/s02/admissions.parquet',
                          columns=['signal_date', 'security_id', 'ticker'])
    s02 = s02.assign(signal_date=s02.signal_date.astype(str))
    selected = s02.loc[s02.security_id.isin({FISERV, WALMART, *CORPORATE_CASES})]
    frozen = selected.set_index(['signal_date', 'security_id'], verify_integrity=True).ticker.to_dict()
    issues = json.loads((HERE / 'listings.json').read_text())

    targets = defaultdict(set)
    pending = []
    ending_days = [month['scheduled_trade_date'] for month in monthly[1:]] + [terminal]
    for month, end in zip(monthly, ending_days, strict=True):
        signal, entry = month['signal_date'], month['scheduled_trade_date']
        for security, issue in issues.items():
            literal = frozen.get((signal, security))
            row = {'signal': signal, 'security_id': security, 'frozen_ticker': literal,
                   'entry': entry, 'end': end}
            pending.append(row)
            if literal is None:
                continue
            for label, day in [('entry', entry), ('end', end)]:
                symbol, venue = resolve(issue, day, signal)
                row[f'{label}_ticker'] = symbol
                row[f'{label}_venue'] = venue
                targets[day].update((literal, symbol))

    for security, days in TRANSFER_SESSIONS.items():
        issue = issues[security]
        symbols = {issue['initial'][0], *(event['listing'][0] for event in issue['transfers'])}
        for day in days:
            targets[day].update(symbols)
    for day in PBCT_FRACTION_SESSIONS:
        targets[day].add('MTB')
    quotes, receipts = load_quotes(targets, boundaries, extra_cta, calendar['raw_cta_receipts'])

    for row in pending:
        literal = row['frozen_ticker']
        for label in ('entry', 'end'):
            if literal is None:
                continue
            day, venue = row[label], row[f'{label}_venue']
            row[f'{label}_literal_cta_usd'] = mark(quotes, day, literal, venue)
            row[f'{label}_dated_cta_usd'] = mark(quotes, day, row[f'{label}_ticker'], venue)

    def restored(row, label):
        return (row.get(f'{label}_literal_cta_usd') is None
                and row.get(f'{label}_dated_cta_usd') is not None)

    fiserv = [row for row in pending if row['security_id'] == FISERV]
    wal = [row for row in pending if row['security_id'] == WALMART]
    mtb = {day: Decimal(str(mark(quotes, day, 'MTB', 'XNYS'))) for day in PBCT_FRACTION_SESSIONS}
    average = sum(mtb.values()) / len(mtb)
    payment = (average * Decimal('0.8')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    summary = {
        'signals': len(monthly),
        'terminal_mark': terminal,
        'fiserv_present': sum(row['frozen_ticker'] is not None for row in fiserv),
        'fiserv_absent_signals': [row['signal'] for row in fiserv if row['frozen_ticker'] is None],
        'fiserv_stale_signal_tickers': sum(
            row['frozen_ticker'] not in (None, resolve(issues[FISERV], row['signal'], row['signal'])[0])
            for row in fiserv),
        'fiserv_restored_entry_marks': sum(restored(row, 'entry') for row in fiserv),
        'fiserv_restored_end_marks': sum(restored(row, 'end') for row in fiserv),
        'fiserv_restored_same_venue_pairs': sum(
            row.get('entry_venue') == row.get('end_venue')
            and row.get('entry_dated_cta_usd') is not None and row.get('end_dated_cta_usd') is not None
            and (restored(row, 'entry') or restored(row, 'end')) for row in fiserv),
        'walmart_present': sum(row['frozen_ticker'] is not None for row in wal),
        'walmart_venue_changes_within_interval': [
            row['signal'] for row in wal
            if row.get('entry_venue') != row.get('end_venue')],
        'corporate_cases_in_s02': [
            {'security_id': security, 'signal': signal, 'ticker': frozen[(signal, security)]}
            for security, signal in CORPORATE_CASES.items()],
        'transfer_session_cta': {
            day: {symbol: {'primary_cta_code': row['cta_primary_listing_market'] or None,
                           'primary_cta_close_usd': row['cta_primary_close_usd']}
                  for symbol, row in sorted(quotes[day].items())}
            for days in TRANSFER_SESSIONS.values() for day in days},
        'fiserv_october_entry_print': fiserv_october_entry(nyse_trades, quotes),
        'pbct_fractional_entitlement_example': {
            'assumed_eligible_pbct_shares_one_holder': 100,
            'whole_mtb_shares_due': 11,
            'fractional_mtb_shares_due_in_cash': '0.8',
            'mtb_nyse_close_usd': {day: str(price) for day, price in mtb.items()},
            'mtb_five_close_mean_usd': str(average),
            'contract_gross_cash_due_usd': str(payment),
            'customer_cash_availability_date': None,
        },
        'strict_months_in_frozen_release': calendar['strict_months_in_frozen_release'],
        'minimum_common_completed_months': reserved['minimum_common_completed_months'],
        'raw_cta_receipts': receipts,
    }
    fields = ['signal', 'security_id', 'frozen_ticker']
    for label in ('entry', 'end'):
        fields.extend([label, f'{label}_ticker', f'{label}_venue',
                       f'{label}_literal_cta_usd', f'{label}_dated_cta_usd'])
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(pending)
    return {'evidence.json': json.dumps(summary, indent=2) + '\n', 'by_signal.csv': output.getvalue()}


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ('root', 'boundaries', 'extra-cta', 'calendar', 'nyse-trades'):
        parser.add_argument(f'--{option}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, body in audit(args.root, args.boundaries, args.extra_cta, args.calendar, args.nyse_trades).items():
        path = HERE / name
        if args.check:
            if path.read_text() != body:
                raise SystemExit(f'Артефакт отличается: {path}')
        else:
            path.write_text(body)


if __name__ == '__main__':
    main()
