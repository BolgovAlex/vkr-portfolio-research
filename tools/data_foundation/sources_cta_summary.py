"""Verify developed S04 prices against public CTA Tape A/B daily summaries."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
from http.client import HTTPException
import io
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/data_foundation/sources'
INDEX = 'https://ftp.nyse.com/cts_summary_files/'
END = pd.Timestamp('2021-12-31')
PILOT = ['2014-01-02', '2018-10-01', '2020-12-01', '2021-01-04', '2021-04-01']
TOLERANCE = 0.01
MARKS = ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
OPENS = ROOT / 'research/stage_close/s04_causal/next_open_diagnostics.parquet'
BARS = ROOT / 'data/release_v1/prices/daily_panel.parquet'
BVL = ROOT / 'research/stages/s04/followup/quote_matches.csv'
KEY = ['signal_date', 'security_id', 'next_scheduled_session']


def get(url):
    for attempt in range(3):
        try:
            request = Request(url, headers={'User-Agent': 'VKR academic price validation/1.0'})
            with urlopen(request, timeout=45) as response:
                body = response.read()
                expected = response.headers.get('Content-Length')
                if expected and len(body) != int(expected):
                    raise IOError('Content-Length does not match response body')
                return body, {
                    'url': response.url, 'http_status': response.status, 'bytes': len(body),
                    'sha256': hashlib.sha256(body).hexdigest(),
                    'last_modified': response.headers.get('Last-Modified'),
                    'http_response_date': response.headers.get('Date'),
                    'etag': response.headers.get('ETag'),
                }
        except (HTTPError, URLError, IOError, HTTPException) as error:
            if attempt == 2 or isinstance(error, HTTPError) and error.code == 404:
                raise
            time.sleep(2 ** attempt)


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def load_population():
    marks = pd.read_parquet(MARKS)
    marks = marks.loc[marks.nominal_mark_admitted & marks.next_scheduled_session.le(END),
                      [*KEY, 'source_symbol', 'v1_security_id', 'provider_to_nominal_scale']]
    opens = pd.read_parquet(OPENS)
    opens = opens.loc[opens.next_scheduled_session.le(END)].drop(columns='filled')
    marks = marks.merge(opens, on=KEY, validate='one_to_one')
    assert len(marks) == len(opens) and not marks.duplicated(['next_scheduled_session', 'source_symbol']).any()
    bars = pd.read_parquet(BARS, columns=['date', 'security_id', 'source_symbol', 'close_provider',
                                         'source_kind'])
    bars['date'] = pd.to_datetime(bars.date)
    bars = bars.loc[bars.date.le(END) & bars.source_kind.eq('yahoo_1d')].drop(columns='source_kind')
    bars = bars.rename(columns={'date': 'next_scheduled_session', 'security_id': 'v1_security_id'})
    marks = marks.merge(bars, on=['next_scheduled_session', 'v1_security_id', 'source_symbol'],
                        how='left', validate='one_to_one')
    marks['proxy_close_usd'] = (marks.close_provider * marks.provider_to_nominal_scale).round(2)
    marks.loc[~marks.outcome_status.eq('open_candidate_only_no_independent_status_or_fill'), 'proxy_close_usd'] = None
    bvl = pd.read_csv(BVL, parse_dates=['signal_date', 'session', 'previous_day'])
    bvl = bvl.loc[bvl.identity_check.eq('dated_cusip_match') & bvl.signal_date.eq(bvl.previous_day)
                  & bvl.session.le(END), ['signal_date', 'session', 'security_id', 'venue', 'open', 'close']]
    bvl = bvl.rename(columns={'session': 'next_scheduled_session', 'venue': 'bvl_venue',
                              'open': 'bvl_open_usd', 'close': 'bvl_close_usd'})
    return marks.merge(bvl, on=KEY, how='left', validate='one_to_one')


def archive_index():
    data, receipt = get(INDEX)
    rows = re.findall(rb'href="(CTA\.(?:Summary|Summ)\.EODSUM\.(20\d{6})\.csv)">[^<]+</a>[^\r\n]*? (\d+)\s*\r?\n', data)
    indexed = {}
    for filename, raw_day, size in rows:
        day = datetime.strptime(raw_day.decode(), '%Y%m%d').date()
        if day <= END.date():
            if day not in indexed or filename.startswith(b'CTA.Summary.'):
                indexed[day] = (filename.decode(), int(size))
    assert date(2014, 1, 2) in indexed and END.date() in indexed
    return indexed, receipt


def amount(value):
    try:
        result = Decimal(value.strip().strip('_'))
    except InvalidOperation:
        return None
    return str(result) if result.is_finite() and result > 0 else None


def parse_summary(body, symbols, day):
    source = io.BytesIO(body)
    banner = source.readline()
    expected_date = f'{day.strftime("%b")} {day.day} '
    compact_banner = re.sub(r'\s+', ' ', banner.decode('ascii').strip()).replace(' 0', ' ')
    if (expected_date not in compact_banner or str(day.year) not in compact_banner):
        raise ValueError(f'Unexpected date in source banner for {day}: {banner!r}')
    header = source.readline()
    names = next(csv.reader([header.decode('ascii')]))
    old = 'MsgCat' in names
    if not old and 'Msg Cat/Type' not in names:
        raise ValueError(f'Unrecognized schema: {names}')
    schema = 'legacy' if old else 'pillar_transition' if 'tick' in names else 'pillar'
    columns = {name: names.index(name) for name in names}

    def legacy(row):
        if (row[columns['MsgCat']] != 'Equity' or row[columns['MsgType']] not in ('Con_EOD', 'Part_EOD')
                or row[columns['Suffix']].strip()):
            return None
        return {'kind': {'Con_EOD': 'consolidated', 'Part_EOD': 'participant'}[row[columns['MsgType']]],
                'market': row[columns['PartId']], 'primary': '', 'time': row[columns['OutputTime']],
                'sequence': row[columns['SeqNum']], 'prior_close': row[columns['PrClsDate']].strip(),
                'open': amount(row[columns['OpenPrice']]), 'close': amount(row[columns['LastPrice']]),
                'volume': amount(row[columns['TotVolume']]), 'tape': row[columns['Network']]}

    def modern(row):
        types = {'ConsolidatedEODSummary': 'consolidated', 'ParticipantEODSummary': 'participant',
                 'ConsEOD': 'consolidated', 'PartEOD': 'participant'}
        if row[columns['instrumentType']] != 'Equity' or row[columns['Msg Cat/Type']] not in types:
            return None
        return {'kind': types[row[columns['Msg Cat/Type']]], 'market': row[columns['partiId']],
                'primary': row[columns['primaryListingMarketPartiId']], 'time': row[columns['TransTime']],
                'sequence': row[columns['SeqNum']], 'prior_close': row[columns['prevClosePriceDate']].strip().strip('_'),
                'open': amount(row[columns['openPrice']]), 'close': amount(row[columns['lastClosePrice']]),
                'volume': amount(row[columns['totalVolume']]), 'tape': ''}

    selected = io.BytesIO()
    selected.writelines((banner, header))
    parser = legacy if old else modern
    latest = {symbol: {} for symbol in symbols}
    revisions = {symbol: set() for symbol in symbols}
    kept = 0
    for line_number, line in enumerate(source, start=3):
        fields = line.split(b',', columns['Symbol'] + 1)
        if len(fields) <= columns['Symbol']:
            continue
        symbol = fields[columns['Symbol']].decode('ascii').strip()
        if symbol not in latest:
            continue
        row = next(csv.reader([line.decode('ascii')]))
        decoded = parser(row)
        if decoded is None:
            continue
        selected.write(line)
        kept += 1
        decoded['source_line'] = line_number
        if decoded['kind'] == 'consolidated':
            key = ('consolidated', '')
            revisions[symbol].add((decoded['close'], decoded['prior_close']))
        else:
            key = ('participant', decoded['market'])
        decoded['order'] = (decoded['time'], Decimal(decoded['sequence'].lstrip('_')), line_number)
        previous = latest[symbol].get(key)
        if previous is None or decoded['order'] > previous['order']:
            latest[symbol][key] = decoded

    outcomes = []
    for symbol, messages in sorted(latest.items()):
        consol = messages.get(('consolidated', ''), {})
        primary = consol.get('primary', '')
        participant = messages.get(('participant', primary), {})
        fresh_consol = bool(consol.get('close') and consol.get('volume') and not consol.get('prior_close'))
        fresh_participant = bool(participant.get('close') and participant.get('volume') and not participant.get('prior_close'))
        outcomes.append({
            'next_scheduled_session': pd.Timestamp(day), 'source_symbol': symbol,
            'cta_consolidated_close_usd': float(consol['close']) if fresh_consol else None,
            'cta_consolidated_close_raw': consol.get('close'), 'cta_consolidated_price_iterations': len(revisions[symbol]),
            'cta_consolidated_volume': consol.get('volume'), 'cta_consolidated_prev_close_date': consol.get('prior_close'),
            'cta_consolidated_time': consol.get('time'), 'cta_consolidated_source_line': consol.get('source_line'),
            'cta_primary_listing_market': primary, 'cta_tape_legacy': consol.get('tape'),
            'cta_primary_open_usd': float(participant['open']) if fresh_participant and participant.get('open') else None,
            'cta_primary_close_usd': float(participant['close']) if fresh_participant else None,
            'cta_primary_volume': participant.get('volume'), 'cta_primary_time': participant.get('time'),
            'cta_primary_source_line': participant.get('source_line'),
        })
    return outcomes, selected.getvalue(), kept, schema


def audit_day(day, symbols, filename, size, snapshots, offline):
    path = snapshots / f'{day}.csv.gz'
    receipt_path = snapshots / f'{day}.json'
    if path.exists() and receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        parsed_empty = receipt['retained_count'] == 0 and receipt.get('parser_version', 1) < 2
        if receipt['symbols'] == sorted(symbols) and receipt['bytes'] == size and not parsed_empty:
            cached = gzip.decompress(path.read_bytes())
            if hashlib.sha256(cached).hexdigest() != receipt['subset_sha256']:
                raise ValueError(f'Snapshot checksum mismatch: {path}')
            reparsed, _, kept, _ = parse_summary(cached, symbols, day)
            for encountered, original in zip(reparsed, receipt['rows'], strict=True):
                del encountered['next_scheduled_session']
                for field in ('cta_consolidated_source_line', 'cta_primary_source_line'):
                    encountered[field] = original[field]
                if encountered != original:
                    raise ValueError(f'Cached rows disagree with archived payload: {path}')
            if kept != receipt['retained_count']:
                raise ValueError(f'Cached retained count disagrees with archived payload: {path}')
            return receipt, receipt['rows']
    if offline:
        raise ValueError(f'No frozen snapshot for {day}')
    body, receipt = get(INDEX + filename)
    if receipt['bytes'] != size:
        raise ValueError(f'Archive index size does not match HTTP body for {day}')
    rows, evidence, row_count, schema = parse_summary(body, symbols, day)
    snapshot_bytes = gzip.compress(evidence, mtime=0)
    receipt.update({'date': str(day), 'schema': schema, 'parser_version': 2, 'retained_count': row_count,
                    'subset_sha256': hashlib.sha256(evidence).hexdigest(),
                    'subset_gzip_sha256': hashlib.sha256(snapshot_bytes).hexdigest(), 'symbols': sorted(symbols)})
    path.write_bytes(snapshot_bytes)
    cache = dict(receipt)
    cache['rows'] = [{field: value for field, value in row.items() if field != 'next_scheduled_session'} for row in rows]
    receipt_path.write_text(json.dumps(cache, ensure_ascii=False) + '\n', encoding='utf-8')
    return receipt, cache['rows']


def comparison(rows, first, second):
    paired = rows[first].notna() & rows[second].notna()
    delta = (rows[first] - rows[second]).abs().round(7)
    return {'pairs': int(paired.sum()), 'within_cent': int(delta.le(TOLERANCE).sum()),
            'above_one_usd': int(delta.gt(1).sum())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['pilot', 'all'], default='pilot')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--cache', type=Path, default=OUT / 'cta_snapshots')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    population = load_population()
    index_path = OUT / 'cta_index_development.csv'
    if args.offline:
        with index_path.open(newline='', encoding='utf-8') as index_file:
            indexed = {date.fromisoformat(row['session']): (row['published_filename'], int(row['file_size_bytes']))
                       for row in csv.DictReader(index_file)}
        index_receipt = json.loads((OUT / 'cta_summary_pilot.json').read_text(encoding='utf-8'))['archive_index']
    else:
        indexed, index_receipt = archive_index()
    sessions = sorted({value.date() for value in population.next_scheduled_session})
    covered = [day for day in sessions if day in indexed]
    selected = [date.fromisoformat(day) for day in PILOT] if args.mode == 'pilot' else covered
    total_bytes = sum(indexed[day][1] for day in covered)
    print(f'CTA index: {len(covered)} of {len(sessions)}, {total_bytes:,} bytes for all matches', flush=True)
    groups = {day.date(): set(frame.source_symbol) for day, frame in population.groupby('next_scheduled_session')}
    receipts, matches, errors = {}, [], {}
    with ThreadPoolExecutor(max_workers=args.workers) as jobs:
        futures = {jobs.submit(audit_day, day, groups[day], *indexed[day], args.cache, args.offline): day for day in selected}
        for task in as_completed(futures):
            day = futures[task]
            try:
                receipt, rows = task.result()
            except (HTTPError, URLError, IOError, HTTPException, ValueError) as error:
                errors[str(day)] = str(error)
                print(f'{day}: {error}', flush=True)
                continue
            receipts[str(day)] = {key: value for key, value in receipt.items() if key not in {'symbols', 'rows'}}
            matches.extend(dict(row, next_scheduled_session=pd.Timestamp(day)) for row in rows)
            print(f'{day}: {receipt["bytes"]:,} bytes, {receipt["retained_count"]:,} selected messages', flush=True)
    if not matches:
        raise RuntimeError(f'No successful retrievals: {errors}')
    combined = pd.DataFrame(matches)
    rows = population.merge(combined, on=['next_scheduled_session', 'source_symbol'], validate='one_to_one')
    rows = rows.sort_values(['next_scheduled_session', 'source_symbol']).drop(columns='close_provider')
    per_month = rows.groupby('next_scheduled_session').agg(
        eligible=('security_id', 'size'), consolidated=('cta_consolidated_close_usd', 'count'),
        primary_open=('cta_primary_open_usd', 'count'), primary_close=('cta_primary_close_usd', 'count'),
    )
    comparisons = {f'{left}__{right}': comparison(rows, left, right) for left, right in (
        ('cta_consolidated_close_usd', 'proxy_close_usd'), ('cta_primary_close_usd', 'proxy_close_usd'),
        ('cta_primary_open_usd', 'nominal_open_candidate_usd'), ('cta_consolidated_close_usd', 'bvl_close_usd'),
        ('cta_primary_close_usd', 'bvl_close_usd'), ('cta_primary_open_usd', 'bvl_open_usd'),
        ('cta_primary_close_usd', 'cta_consolidated_close_usd'),
    )}
    stem = f'cta_summary_{args.mode}'
    row_path = OUT / f'{stem}_rows.csv.gz'
    month_path = OUT / f'{stem}_coverage.csv'
    rows.to_csv(row_path, index=False, compression={'method': 'gzip', 'mtime': 0})
    per_month.to_csv(month_path)
    if not args.offline:
        with index_path.open('w', newline='', encoding='utf-8') as index_file:
            writer = csv.writer(index_file)
            writer.writerow(['session', 'published_filename', 'file_size_bytes', 's04_next_scheduled_session'])
            writer.writerows((day, filename, size, day in sessions) for day, (filename, size) in sorted(indexed.items()))
    digest_paths = [MARKS, OPENS, BARS, BVL, Path(__file__), row_path, month_path, index_path]
    input_and_output_hashes = {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in digest_paths}
    evidence = {'audit_run_at_utc': datetime.now(timezone.utc).isoformat(), 'data_cutoff': str(END.date()),
                'used_frozen_snapshots_only': args.offline,
                'status': 'partial' if errors else 'executed', 'mode': args.mode, 'requested_sessions': len(selected),
                'archive_index': index_receipt, 'indexed_development_sessions': len(indexed),
                's04_development_sessions': len(sessions), 's04_sessions_in_index': len(covered),
                's04_sessions_index_total_bytes': total_bytes,
                'missing_s04_sessions_from_first_indexed': [str(day) for day in sessions if day >= min(indexed) and day not in covered],
                'downloaded': receipts, 'errors': errors, 'joined_keys': len(rows), 'comparisons': comparisons,
                'hashes': input_and_output_hashes, 'elapsed_seconds': round(time.monotonic() - start, 2),
                'source_type': 'CTA Tape A/B end-of-day summary. Snapshot of current archive, not certified immutable.',
                'comparison_unit': 'USD per share, absolute difference within 0.01',
                'unsupported': ['US Tape C', 'time of individual trade', 'execution status', 'tradable liquidity', 'CUSIP'],
                'model_training': False, 'seed': None, 'python_pandas': pd.__version__}
    (OUT / f'{stem}.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(comparisons, indent=2), flush=True)


if __name__ == '__main__':
    main()
