"""Reproduce the S04 evidence audit. Use --refresh to fetch public source snapshots."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
from decimal import Decimal
from hashlib import sha256
import csv
import io
import json
from pathlib import Path
import re
import subprocess
import unicodedata

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'research/stages/s04/followup'
CAUSAL = ROOT / 'research/stage_close/s04_causal'
OPENINGS = CAUSAL / 'next_open_diagnostics.parquet'
MARKS = CAUSAL / 'nominal_signal_marks.parquet'
NY_HALT = 'https://www.nyse.com/api/trade-halts/historical/download'
BVL = 'https://documents.bvl.com.pe/pubdif/boldia/{day}.pdf'
FINRA = 'https://cdn.finra.org/equity/regsho/daily/CNMSshvol{day}.txt'
DEVELOPMENT_END = date(2021, 12, 31)
HALT_RUN_START = date(2019, 8, 23)
OPEN_ET = time(9, 30)
PRICE = r'(?:\d[\d,]*(?:\.\d+)?|\.\d+)'
LINE = re.compile(
    r'^\s*(?:(?P<isin>[A-Z]{2}[A-Z0-9]{10})\s+)?(?P<symbol>[A-Z0-9][A-Z0-9.\-]*)'
    r'\s{2,}(?P<issuer>.*?)\s{2,}(?P<venue>NYSE Arca|NASDAQ|NYSE)\s{2,}.*?'
    rf'(?P<previous>{PRICE})\s+(?P<previous_day>\d\d/\d\d/(?:\d{{4}}|\d{{2}}))'
    rf'\s+(?P<open>{PRICE})\s+(?P<close>{PRICE})\s+(?P<high>{PRICE})\s+(?P<low>{PRICE})'
    r'\s+(?P<volume>\d[\d,]*)\b'
)
VENUE_MIC = {'NYSE': 'XNYS', 'NASDAQ': 'XNAS', 'NYSE Arca': 'ARCX'}
KIND = 'open_candidate_only_no_independent_status_or_fill'
HALT_FIELDS = ['Halt Date', 'Halt Time', 'Symbol', 'Name', 'Exchange', 'Reason', 'Resume Date', 'NYSE Resume Time']


def digest(contents):
    return sha256(contents).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def save_csv(path, rows, fields):
    with path.open('w', encoding='utf-8', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def iso_date(value):
    if not value:
        return None
    return date.fromisoformat(value)


def fetch_halts():
    result = requests.get(NY_HALT, timeout=30)
    result.raise_for_status()
    records = io.BytesIO(result.content)
    header = records.readline().decode('utf-8-sig')
    cutoff = DEVELOPMENT_END.isoformat().encode('ascii')
    allowed = [line.decode('utf-8') for line in records
               if re.match(rb'^\d{4}-\d{2}-\d{2},', line) and line[:10] <= cutoff]
    source = csv.DictReader([header, *allowed])
    assert source.fieldnames == HALT_FIELDS
    rows = []
    for row in source:
        try:
            day = iso_date(row['Halt Date'])
        except ValueError:
            continue
        if day is None or day > DEVELOPMENT_END:
            continue
        if row['Resume Date'] and iso_date(row['Resume Date']) > DEVELOPMENT_END:
            row['Resume Date'] = ''
            row['NYSE Resume Time'] = ''
        rows.append(row)
    save_csv(OUT / 'nyse_halts_development.csv', rows, source.fieldnames)
    return {'url': NY_HALT, 'http_status': result.status_code, 'http_date': result.headers.get('Date'),
            'response_sha256': digest(result.content), 'response_bytes': len(result.content)}


def parse_bvl(day, contents):
    source = subprocess.run(['pdftotext', '-enc', 'UTF-8', '-layout', '-', '-'],
                            input=contents, capture_output=True, check=True).stdout.decode('utf-8')
    rows = []
    for page, value in enumerate(source.split('\f'), start=1):
        normalized = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode().upper()
        if not all(term in normalized for term in
                   ('NEGOCIACION EN BOLSAS EXTRANJERAS', 'APERTURA', 'MAXIMA', 'MINIMA')):
            continue
        for line in value.splitlines():
            match = LINE.match(line)
            if not match:
                continue
            row = match.groupdict()
            previous_pattern = '%d/%m/%Y' if len(row['previous_day']) == 10 else '%d/%m/%y'
            row['previous_day'] = datetime.strptime(row['previous_day'], previous_pattern).date().isoformat()
            if row['previous_day'] >= day:
                continue
            for field in ('previous', 'open', 'close', 'high', 'low', 'volume'):
                row[field] = row[field].replace(',', '')
            low, high = Decimal(row['low']), Decimal(row['high'])
            if not 0 < low <= min(Decimal(row['open']), Decimal(row['close'])):
                continue
            if high < max(Decimal(row['open']), Decimal(row['close'])) or int(row['volume']) <= 0:
                continue
            row['page'] = page
            row['mic'] = VENUE_MIC[row['venue']]
            rows.append(row)
    return rows


def fetch_bvl(day):
    url = BVL.format(day=day.replace('-', ''))
    receipt = {'session': day, 'url': url, 'rows': []}
    for attempt in range(2):
        try:
            result = requests.get(url, timeout=20)
            receipt['http_status'] = result.status_code
            if result.status_code in {403, 404}:
                return receipt
            result.raise_for_status()
        except requests.RequestException as error:
            receipt['error'] = type(error).__name__
            continue
        receipt.pop('error', None)
        contents = result.content
        receipt['sha256'] = digest(contents)
        receipt['bytes'] = len(contents)
        if contents.startswith(b'%PDF'):
            receipt['rows'] = parse_bvl(day, contents)
        return receipt
    return receipt


def local_keys():
    columns = ['signal_date', 'security_id', 'source_symbol', 'close_nominal_candidate_usd']
    marks = pd.read_parquet(MARKS, columns=columns, filters=[('nominal_mark_admitted', '=', True)])
    diagnostics = pd.read_parquet(OPENINGS)
    rows = diagnostics.merge(marks, on=['signal_date', 'security_id'], validate='one_to_one')
    assert len(rows) == len(diagnostics) == len(marks)
    assert rows['security_id'].str.fullmatch(r'CUSIP\.[A-Z0-9]{9}').all()
    assert not rows['filled'].any()
    assert rows['signal_date'].max().date() <= DEVELOPMENT_END
    return rows


def classify_halts(keys, rows):
    by_symbol = defaultdict(list)
    for row in rows:
        assert iso_date(row['Halt Date']) <= DEVELOPMENT_END
        by_symbol[row['Symbol']].append(row)
    matches = []
    for key in keys.itertuples(index=False):
        day = key.next_scheduled_session.date()
        if not HALT_RUN_START <= day <= DEVELOPMENT_END:
            continue
        for row in by_symbol.get(key.source_symbol, ()):
            start_day = iso_date(row['Halt Date'])
            end_day = iso_date(row['Resume Date'])
            if start_day > day or (end_day is not None and end_day < day):
                continue
            if start_day == day and time.fromisoformat(row['Halt Time']) > OPEN_ET:
                status = 'started_after_scheduled_open'
            elif not end_day or not row['NYSE Resume Time']:
                status = 'unresolved_resume'
            elif end_day > day or time.fromisoformat(row['NYSE Resume Time']) > OPEN_ET:
                status = 'overlaps_scheduled_open'
            else:
                status = 'resumed_by_scheduled_open'
            matches.append({'signal_date': key.signal_date.date().isoformat(),
                            'session': day.isoformat(), 's02_security_id': key.security_id,
                            'opening_relation_ET': status, **row})
    return matches


def compare_bvl(keys, bulletins):
    indexed = defaultdict(list)
    for receipt in bulletins:
        for row in receipt['rows']:
            indexed[receipt['session'], row['symbol']].append((receipt, row))
    matched = []
    for key in keys.itertuples(index=False):
        session = key.next_scheduled_session.date().isoformat()
        options = indexed.get((session, key.source_symbol), [])
        if len(options) != 1:
            continue
        receipt, row = options[0]
        signal = key.signal_date.date().isoformat()
        isin = row['isin'] or ''
        identity = 'symbol_only'
        if isin:
            identity = 'dated_cusip_match' if isin[2:-1] == key.security_id[6:] else 'different_isin'
        candidate = key.nominal_open_candidate_usd
        has_price = key.outcome_status == KIND and pd.notna(candidate)
        open_delta = abs(Decimal(str(candidate)) - Decimal(row['open'])) if has_price else None
        exact = (identity == 'dated_cusip_match' and row['previous_day'] == signal
                 and open_delta is not None and open_delta <= Decimal('0.01'))
        matched.append({'signal_date': signal, 'session': session, 'security_id': key.security_id,
                        **row, 'identity_check': identity, 'day_reported_open_only': True,
                        'candidate_open_usd': candidate if has_price else None,
                        'absolute_open_delta_usd': str(open_delta) if has_price else None,
                        'reconciled_open_to_cent': exact,
                        'source_url': receipt['url'], 'source_sha256': receipt['sha256']})
    return matched


def fetch_finra(day, symbols):
    compact = day.replace('-', '')
    url = FINRA.format(day=compact)
    result = requests.get(url, timeout=20)
    result.raise_for_status()
    lines = result.content.decode('utf-8-sig').splitlines()
    assert int(lines[-1]) == len(lines) - 2
    reader = csv.DictReader(lines[:-1], delimiter='|')
    assert reader.fieldnames == ['Date', 'Symbol', 'ShortVolume', 'ShortExemptVolume', 'TotalVolume', 'Market']
    rows = [row for row in reader if row['Symbol'] in symbols and row['Date'] == compact]
    return {'day': day, 'source_url': url, 'sha256': digest(result.content),
            'http_status': result.status_code, 'records_before_selection': len(lines) - 2, 'rows': rows}


def compare_finra(halt_matches, refresh):
    symbols_by_day = defaultdict(set)
    for row in halt_matches:
        if row['opening_relation_ET'] == 'unresolved_resume':
            symbols_by_day[row['session']].add(row['Symbol'])
    early_controls = {'2020-06-24': {'TMUS'}, '2020-11-09': {'BIIB'}}
    symbols_by_day.update(early_controls)
    path = OUT / 'finra_observations.json'
    if refresh or not path.exists():
        with ThreadPoolExecutor(max_workers=6) as pool:
            sources = list(pool.map(lambda day: fetch_finra(day, symbols_by_day[day]), sorted(symbols_by_day)))
        write_json(path, sources)
    sources = json.loads(path.read_text(encoding='utf-8'))
    assert sorted(source['day'] for source in sources) == sorted(symbols_by_day)
    assert all(row['Symbol'] in symbols_by_day[source['day']] for source in sources for row in source['rows'])
    volumes = {(source['day'], row['Symbol']): int(row['TotalVolume'])
               for source in sources for row in source['rows']}
    assert sum(len(source['rows']) for source in sources) == len(volumes)
    for row in halt_matches:
        row['finra_reported_regular_hours_volume'] = volumes.get((row['session'], row['Symbol']))
    controls = {f'{day} {symbol}': volumes.get((day, symbol))
                for day, symbols in early_controls.items() for symbol in symbols}
    return path, controls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true')
    args = parser.parse_args()
    keys = local_keys()
    days = sorted({value.date().isoformat() for value in keys['next_scheduled_session']
                   if value.date() <= DEVELOPMENT_END})
    sources_path = OUT / 'source_download.json'
    bvl_path = OUT / 'bvl_observations.json'
    halt_path = OUT / 'nyse_halts_development.csv'
    if args.refresh:
        OUT.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=9) as pool:
            halt_download = pool.submit(fetch_halts)
            bulletins = list(pool.map(fetch_bvl, days))
        write_json(sources_path, halt_download.result())
        write_json(bvl_path, bulletins)
    bulletins = json.loads(bvl_path.read_text(encoding='utf-8'))
    assert sorted(receipt['session'] for receipt in bulletins) == days
    with halt_path.open(encoding='utf-8', newline='') as source:
        halt_rows = list(csv.DictReader(source))
    halt_matches = classify_halts(keys, halt_rows)
    finra_path, finra_controls = compare_finra(halt_matches, args.refresh)
    matches = compare_bvl(keys, bulletins)
    save_csv(OUT / 'halt_matches.csv', halt_matches,
             ['signal_date', 'session', 's02_security_id', 'opening_relation_ET',
              'finra_reported_regular_hours_volume', *HALT_FIELDS])
    save_csv(OUT / 'quote_matches.csv', matches, list(matches[0]))
    known_marketwide = {'2020-03-09', '2020-03-12', '2020-03-16', '2020-03-18'}
    marketwide = {day: sorted({row['Reason'] for row in halt_rows if row['Halt Date'] == day})
                  for day in sorted(known_marketwide)}
    halt_window = keys['next_scheduled_session'].between(pd.Timestamp(HALT_RUN_START),
                                                        pd.Timestamp(DEVELOPMENT_END))
    exact = [row for row in matches if row['reconciled_open_to_cent']]
    scale_changes = {}
    for day, ratio in [('2020-12-01', Decimal('0.7733')), ('2021-01-04', Decimal('0.7827'))]:
        scale_changes[day] = {'ratio': str(ratio), 'cusip_matches_with_ratio_near_0_0001': sum(
            abs(Decimal(row['open']) / Decimal(str(row['candidate_open_usd'])) - ratio) <= Decimal('0.0001')
            for row in matches if row['session'] == day and row['identity_check'] == 'dated_cusip_match'
            and row['candidate_open_usd'] is not None)}
    report = {
        'population': {'keys': len(keys), 'order_days_through_predeclared_cutoff': len(days),
                       'signal_dates': int(keys['signal_date'].nunique()),
                       'outside_cutoff_keys': int(sum(d.date() > DEVELOPMENT_END
                                                      for d in keys['next_scheduled_session'])),
                       'strictly_admitted_new_keys': 0},
        'nyse_halts': {'year_counts': dict(sorted(Counter(row['Halt Date'][:4] for row in halt_rows).items())),
                      'records': len(halt_rows), 'duplicate_records': len(halt_rows) - len({
                          tuple(row.values()) for row in halt_rows}),
                      'earliest': min(row['Halt Date'] for row in halt_rows),
                      'first_contiguous_trading_date': HALT_RUN_START.isoformat(),
                      'candidate_keys_in_main_source_window': int(halt_window.sum()),
                      'scheduled_open_dates_in_main_source_window':
                          int(keys.loc[halt_window, 'next_scheduled_session'].nunique()),
                      'matched_records': len(halt_matches),
                      'matches_by_open_status': dict(Counter(row['opening_relation_ET'] for row in halt_matches)),
                      'missing_resume_with_positive_finra_volume': sum(
                          row['opening_relation_ET'] == 'unresolved_resume'
                          and (row['finra_reported_regular_hours_volume'] or 0) > 0 for row in halt_matches),
                      'finra_post_halt_controls': finra_controls,
                      'listed_reasons_on_known_circuit_breaker_dates': marketwide},
        'bvl_quotes': {'http_counts': dict(Counter(str(b.get('http_status', 'unavailable')) for b in bulletins)),
                       'bulletins_with_parsed_rows': sum(bool(b['rows']) for b in bulletins),
                       'rows_parsed': sum(len(b['rows']) for b in bulletins),
                       'key_matches_by_ticker_with_unambiguous_row': len(matches),
                       'identity_checks': dict(Counter(row['identity_check'] for row in matches)),
                       'price_reconciled_to_cent_with_cusip': len(exact),
                       'cusips_reconciled': len({row['security_id'] for row in exact}),
                       'days_reconciled': len({row['session'] for row in exact}),
                       'bvl_matches_without_execution_timestamp': len(matches),
                       'bvl_unresolved_shared_price_scales': scale_changes},
        'input_sha256': {path.relative_to(ROOT).as_posix(): digest(path.read_bytes())
                         for path in (OPENINGS, MARKS, bvl_path, halt_path, sources_path, finra_path,
                                      Path(__file__).resolve())},
    }
    write_json(OUT / 'result.json', report)
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
