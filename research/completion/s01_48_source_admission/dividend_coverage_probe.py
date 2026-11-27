"""Проверка покрытия альтернативного каталога по пропускам Nasdaq."""

from argparse import ArgumentParser
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_monthly_paths.audit import csv_text


HERE = Path(__file__).resolve().parent
TABLE_COLUMNS = ['Ex-Dividend Date', 'Cash Amount', 'Record Date', 'Pay Date']


def published_terms(folder, receipt):
    if 'file' not in receipt:
        return set(), 'no_us_ticker_page'
    raw = (folder / receipt['file']).read_bytes()
    assert len(raw) == receipt['bytes'] and sha256(raw).hexdigest() == receipt['sha256']
    try:
        tables = pd.read_html(StringIO(raw.decode('utf-8')), flavor='lxml')
    except ValueError as error:
        if 'No tables found' not in str(error):
            raise
        return set(), 'no_history_table'
    matches = [item for item in tables if list(item.columns) == TABLE_COLUMNS]
    if not matches:
        return set(), 'no_history_table'
    table, = matches
    parsed = table.apply(lambda column: pd.to_datetime(column, format='%b %d, %Y', errors='coerce')
                         if column.name != 'Cash Amount' else column)
    events = set()
    for row in parsed.itertuples(index=False, name=None):
        ex_day, amount, record_day, pay_day = row
        if pd.isna(ex_day) or pd.isna(record_day) or pd.isna(pay_day):
            continue
        try:
            rate = Decimal(str(amount).removeprefix('$').replace(',', ''))
        except InvalidOperation:
            continue
        if rate.is_finite() and rate > 0:
            events.add(ex_day.date().isoformat())
    return events, 'history_table'


def issuer_coverage(gaps, matched):
    issuer = pd.read_csv(HERE / 'issuer_dividend_gap_terms.csv', dtype=str, keep_default_na=False)
    observed = set(zip(gaps.security_id, gaps.ex_session, strict=True))
    primary = set(zip(issuer.security_id, issuer.provider_ex_date, strict=True))
    assert len(primary) == len(issuer) and primary == observed - matched
    assert issuer.issuer_source.str.startswith('https://').all()
    assert pd.to_datetime(issuer.issuer_record_date).le(pd.to_datetime(issuer.issuer_payment_date)).all()
    assert issuer.issuer_gross_usd_per_share.map(lambda rate: Decimal(rate) > 0).all()
    has_ex_date = issuer.issuer_ex_date.ne('')
    return {'remaining_issue_dates_with_issuer_rate_record_and_pay': len(primary),
            'issuer_ex_dates_conflicting_with_provider': int((has_ex_date & issuer.issuer_ex_date.ne(issuer.provider_ex_date)).sum()),
            'issuer_ex_dates_unreported': int((~has_ex_date).sum())}


def audit(folder, dividend_events):
    inputs = json.loads((folder / 'receipts.json').read_text())
    source = pd.read_csv(dividend_events, dtype=str, keep_default_na=False)
    gaps = source.loc[source.calendar_terms_state.eq('not_listed') &
                      source.provider_event_types.str.split('|').map(lambda flags: 'dividends' in flags)]
    keys = set(gaps.symbol)
    assert inputs.keys() == keys
    by_symbol = {symbol: published_terms(folder, response) for symbol, response in inputs.items()}
    rows = []
    matched = set()
    for signal, group in gaps.groupby('signal', sort=True):
        found = {(row.security_id, row.ex_session) for row in group.itertuples()
                 if row.ex_session in by_symbol[row.symbol][0]}
        matched.update(found)
        rows.append({'signal': signal, 'provider_dividend_flags_omitted_by_nasdaq': len(group),
                     'same_symbol_ex_date_with_secondary_terms': len(found)})
    assert len(gaps) == sum(row['provider_dividend_flags_omitted_by_nasdaq'] for row in rows)
    return rows, {'requested_symbols': len(keys),
                  'symbols_with_history_table': sum(state == 'history_table' for _, state in by_symbol.values()),
                  'unique_issue_dates_missing_from_nasdaq': len(gaps[['security_id', 'ex_session']].drop_duplicates()),
                  'unique_issue_dates_with_secondary_terms': len(matched),
                  **issuer_coverage(gaps, matched),
                  'symbol_receipts': inputs}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--pages', type=Path, required=True)
    parser.add_argument('--events', type=Path, default=HERE / 'dividend_events.csv.gz')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, summary = audit(args.pages, args.events)
    outputs = {'dividend_secondary_by_month.csv': csv_text(rows),
               'dividend_secondary_receipts.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n'}
    for name, body in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != body:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(body)
    print(json.dumps({key: value for key, value in summary.items() if key != 'symbol_receipts'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
