"""Retain dated CTA source lines and reconstruct nominal spin-off closing marks."""

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from decimal import Decimal
from gzip import compress, decompress
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation.sources_cta_summary import INDEX, archive_index, get
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json

OUT = ROOT / 'research/stages/s04/evidence_r5'
CACHE = ROOT / '.research_work/funds_r4/s04_r5_cta'
RAW = OUT / 'cta_receipts.jsonl.gz'
QUOTES = OUT / 'cta_quotes.csv'
SUMMARY = OUT / 'cta_coverage.json'
PROTOCOL = OUT / 'protocol.json'
DEVELOPMENT_END = date(2021, 12, 31)
REGULAR = {'', 'XD'}


def calendar():
    dates = pd.read_csv(replay.SESSIONS, usecols=['session_date']).session_date
    return [date.fromisoformat(value) for value in dates if value <= str(DEVELOPMENT_END)]


def quote_population():
    active = {}
    sessions = calendar()
    for event in load_json(PROTOCOL)['events']:
        if event['child'] == 'CDK':
            continue
        first = sessions.index(date.fromisoformat(event['ex_date']))
        last = date.fromisoformat(event.get('first_cessation_session', event['last_expected_quote']))
        prior = sessions[first - 1]
        for day in sessions[first - 1:]:
            if day > last:
                break
            symbols = active.setdefault(day, {})
            symbols[event['child']] = None if day == prior else sessions.index(day) - first
            if day in sessions[first - 1:first + 2]:
                symbols[event['parent']] = -1
    return active


def retain(day, body, symbols):
    banner, header, *lines = body.splitlines()
    normalized = re.sub(r'\s+', ' ', banner.decode('ascii')).replace(' 0', ' ')
    assert f'{day:%b} {day.day} ' in normalized and str(day.year) in normalized
    columns = next(csv.reader([header.decode('ascii')]))
    symbol_column = columns.index('Symbol')
    encoded_symbols = {symbol.encode('ascii') for symbol in symbols}
    included = []
    for line_number, line in enumerate(lines, 3):
        fields = line.split(b',', symbol_column + 1)
        if len(fields) > symbol_column and fields[symbol_column].strip() in encoded_symbols:
            included.append([line_number, line.decode('ascii')])
    return [banner.decode('ascii'), header.decode('ascii'), *included]


def fetch_day(day, symbols, archive):
    cache_path = CACHE / f'{day}.json'
    if cache_path.exists():
        return
    filename, size = archive[day]
    url = INDEX + filename
    try:
        body, source = get(url)
    except (HTTPError, URLError, OSError):
        body, source = get(f'{url}?session={day:%Y%m%d}')
    assert len(body) == size
    lines = retain(day, body, symbols)
    record = {'date': str(day), **source, 'symbols': sorted(symbols), 'lines': lines,
              'retained_sha256': sha256(json.dumps(lines).encode()).hexdigest()}
    temporary = cache_path.with_suffix('.part')
    temporary.write_text(json.dumps(record) + '\n', encoding='utf-8')
    temporary.replace(cache_path)


def read_rows(record):
    lines = record['lines']
    assert sha256(json.dumps(lines).encode()).hexdigest() == record['retained_sha256']
    _, header, *data = lines
    rows = csv.DictReader(StringIO('\n'.join([header, *(row[1] for row in data)])))
    return [(number, row) for (number, _), row in zip(data, rows, strict=True)]


def message(row):
    if 'MsgType' in row:
        if row['MsgCat'] != 'Equity' or row['Network'] != 'A' or row['Suffix'].strip() not in REGULAR:
            return None
        types = {'Con_EOD': 'cons', 'Part_EOD': 'part'}
        kind = types.get(row['MsgType'])
        venue = row['PartId'].strip()
        return (kind, venue, row['Suffix'].strip(), row['LastPrice'], row['TotVolume'],
                row['PrClsDate'], row['OutputTime'], row['SeqNum'])
    if row['instrumentType'] != 'Equity':
        return None
    types = {'ConsolidatedEODSummary': 'cons', 'ParticipantEODSummary': 'part',
             'ConsEOD': 'cons', 'PartEOD': 'part'}
    kind = types.get(row['Msg Cat/Type'])
    venue = row['partiId'].strip()
    if kind == 'cons' and row['primaryListingMarketPartiId'].strip() not in ('N', 'NYSE'):
        return None
    return (kind, venue, '', row['lastClosePrice'], row['totalVolume'],
            row['prevClosePriceDate'], row['TransTime'], row['SeqNum'])


def decode(record, rows, symbol):
    messages = {'cons': {}, 'part': {}}
    for number, row in rows:
        if row['Symbol'].strip() != symbol:
            continue
        decoded = message(row)
        if decoded is None:
            continue
        kind, venue, suffix, price, volume, prior_date, time, sequence = decoded
        if kind != 'cons' and (kind != 'part' or venue not in ('N', 'NYSE')):
            continue
        order = (time, Decimal(sequence.strip(' _')), number)
        current = messages[kind].get(suffix)
        if current is None or order > current[0]:
            messages[kind][suffix] = (order, price.strip(' _'), volume.strip(' _'), prior_date.strip(' _'))
    result = {'date': record['date'], 'symbol': symbol, 'close_usd': '', 'status': 'missing_regular_way_rows',
              'cta_close_usd': '', 'nyse_close_usd': '', 'cta_volume': '', 'nyse_volume': '',
              'cta_line': '', 'nyse_line': '', 'cta_suffix': '', 'source': record['url']}
    suffixes = messages['cons'].keys() & messages['part'].keys()
    if len(suffixes) > 1:
        result['status'] = 'ambiguous_regular_way_suffix'
        return result
    if not suffixes:
        return result
    suffix = suffixes.pop()
    con, part = messages['cons'][suffix], messages['part'][suffix]
    result.update(cta_close_usd=con[1], cta_volume=con[2], cta_line=con[0][-1],
                  nyse_close_usd=part[1], nyse_volume=part[2], nyse_line=part[0][-1], cta_suffix=suffix)
    if any(prior or not price or not vol or Decimal(price) <= 0 or int(vol) <= 0
           for _, price, vol, prior in (con, part)):
        result['status'] = 'stale_or_no_trade'
    elif Decimal(con[1]) != Decimal(part[1]) or int(con[2]) < int(part[2]):
        result['status'] = 'consolidated_and_nyse_disagree'
    else:
        result.update(close_usd=con[1], status='confirmed_fresh')
    return result


def build(records, population):
    prices = {}
    for record in records:
        day = date.fromisoformat(record['date'])
        assert day <= DEVELOPMENT_END and record['symbols'] == sorted(population[day])
        rows = read_rows(record)
        for symbol, age in population[day].items():
            if age is not None:
                prices[day, symbol] = decode(record, rows, symbol)
                if age == -1:
                    prices[day, symbol]['status'] += '_parent_boundary'
    frame = pd.DataFrame([prices[key] for key in sorted(prices)])
    coverage = {}
    for event in load_json(PROTOCOL)['events']:
        symbol = event['child']
        if symbol == 'CDK':
            continue
        expected = [day for day in sorted(population)
                    if population[day].get(symbol) is not None and str(day) <= event['last_expected_quote']]
        observed = [day for day in expected if (day, symbol) in prices]
        confirmed = [day for day in observed if prices[day, symbol]['status'] == 'confirmed_fresh']
        good = set(confirmed)
        first_gap = next((day for day in expected if day not in good), None)
        prefix = [day for day in expected if first_gap is None or day < first_gap]
        coverage[symbol] = {'expected_sessions': len(expected), 'source_sessions': len(observed),
                            'confirmed_fresh_sessions': len(confirmed), 'contiguous_sessions': len(prefix),
                            'last_contiguous_session': str(prefix[-1]) if prefix else None,
                            'first_unconfirmed_session': str(first_gap) if first_gap else None,
                            'downloaded_but_unconfirmed': [str(day) for day in observed if day not in good]}
    return frame, coverage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--initial', type=int, help='Collect only the first N sessions for each child')
    parser.add_argument('--symbol', help='Limit new requests to one child')
    parser.add_argument('--date', action='append', help='Limit new requests to designated sessions')
    parser.add_argument('--snapshot-cache', action='store_true', help='Read local saved source excerpts')
    parser.add_argument('--download-only', action='store_true', help='Leave completed source excerpts in the cache')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    assert not (args.refresh and args.check or args.snapshot_cache and args.check)
    assert not args.download_only or args.refresh
    population = quote_population()
    old = load_json(SUMMARY) if SUMMARY.exists() else {}
    failures = old.get('source_errors', {})
    if args.refresh:
        CACHE.mkdir(exist_ok=True, parents=True)
        archive, index_receipt = archive_index()
        jobs = []
        for day, symbols in population.items():
            if args.date and str(day) not in args.date:
                continue
            if args.symbol and args.symbol not in symbols:
                continue
            age = (symbols[args.symbol] if args.symbol else min(age for age in symbols.values() if age is not None))
            jobs.append((-1 if age is None else age, day, symbols))
        jobs.sort()
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(fetch_day, day, symbols, archive): day for age, day, symbols in jobs
                       if args.initial is None or age < args.initial}
            for index, future in enumerate(as_completed(futures), 1):
                try:
                    future.result()
                except Exception as error:
                    day = str(futures[future])
                    failures[day] = f'{type(error).__name__}: {error}'
                    print(day, failures[day], flush=True)
                if index % 20 == 0:
                    print(f'{index}/{len(futures)} CTA sessions, {len(failures)} errors', flush=True)
        if args.download_only:
            return
    else:
        failures, index_receipt = old['source_errors'], old['archive_index']
    if args.refresh or args.snapshot_cache:
        cache_records = [load_json(path) for path in sorted(CACHE.glob('*.json'))]
        for record in cache_records:
            failures.pop(record['date'], None)
        RAW.write_bytes(compress((''.join(json.dumps(row) + '\n' for row in cache_records)).encode(), mtime=0))
    data = decompress(RAW.read_bytes()).decode().splitlines()
    records = [json.loads(line) for line in data]
    for record in records:
        failures.pop(record['date'], None)
    frame, coverage = build(records, population)
    body = frame.to_csv(index=False, lineterminator='\n').encode()
    if args.check:
        assert body == QUOTES.read_bytes()
    else:
        QUOTES.write_bytes(body)
    summary = {'coverage': coverage, 'source_errors': failures, 'archive_index': index_receipt,
               'inputs': [file_info(path) for path in (PROTOCOL, replay.SESSIONS, RAW)],
               'code': file_info(Path(__file__)), 'output': file_info(QUOTES)}
    if args.check:
        assert summary == old
    else:
        save_json(SUMMARY, summary)
    print(coverage, flush=True)


if __name__ == '__main__':
    main()
