"""One-pass Nasdaq quote-info capture and offline audit for frozen S08 roster."""

import argparse
import csv
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
MARKS = HERE.parents[1]
ROOT = HERE.parents[4]
PROTOCOL_PATH = HERE / 'protocol.json'
RESULT_JSON = HERE / 'results.json'
RESULT_CSV = HERE / 'results.csv'


def utc_now():
    return datetime.now(timezone.utc)


def iso_utc(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def sha_bytes(payload):
    return sha256(payload).hexdigest()


def sha_file(path):
    digest = sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def money(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        value = str(value)
    cleaned = value.strip().replace('$', '').replace(',', '')
    if cleaned in ('', '-', 'N/A', '--'):
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def decimal_string(value):
    return '' if value is None else format(value, 'f')


def fraction_string(value):
    return f'{value.numerator}/{value.denominator}'


def as_dict(value):
    return value if isinstance(value, dict) else {}


def load_roster(protocol):
    path = ROOT / protocol['roster']['source_file']
    source = path.read_bytes()
    if sha_bytes(source) != protocol['roster']['source_sha256']:
        raise ValueError('Frozen dec01_prices.csv SHA-256 differs')
    rows = list(csv.DictReader(StringIO(source.decode('utf-8'))))
    if len(rows) != protocol['roster']['source_rows']:
        raise ValueError('Frozen source roster count differs')
    roster = []
    for row in rows:
        symbol, price = row['ticker'], Decimal(row['returned_nocp_usd'])
        if not symbol or price <= 0:
            raise ValueError(f'Invalid USD price reference: {row}')
        roster.append({'symbol': symbol, 'official_previous_close': price,
                       'reference_date': row['date'], 'reference_source': 'Nasdaq NOCP'})
    extra = protocol['roster']['added_reference']
    roster.append({'symbol': extra['symbol'], 'official_previous_close': Decimal(extra['price_usd']),
                   'reference_date': extra['date'], 'reference_source': 'Nasdaq DASH historical daily'})
    if len(roster) != protocol['roster']['count'] or len({row['symbol'] for row in roster}) != len(roster):
        raise ValueError('Expected 150 unique roster symbols')
    canonical = ''.join(f"{row['symbol']},{decimal_string(row['official_previous_close'])}\n" for row in roster).encode()
    symbols = ''.join(f"{row['symbol']}\n" for row in roster).encode()
    if sha_bytes(canonical) != protocol['roster']['canonical_symbol_price_sha256']:
        raise ValueError('Canonical roster SHA-256 differs')
    if sha_bytes(symbols) != protocol['roster']['ordered_symbols_sha256']:
        raise ValueError('Ordered symbol roster SHA-256 differs')
    after_0110 = MARKS / 'dec02_observations/after_0110.json'
    if sha_file(after_0110) != protocol['reference_comparison']['DASH_source_sha256']:
        raise ValueError('Frozen DASH daily receipt differs')
    return roster


def fields_at(payload):
    try:
        obj = as_dict(json.loads(payload.decode('utf-8')))
    except Exception:
        return {}, None, 'invalid_json'
    data = as_dict(obj.get('data'))
    primary = as_dict(data.get('primaryData'))
    secondary = as_dict(data.get('secondaryData'))
    return obj, {'top_level': sorted(obj.keys()) if isinstance(obj, dict) else [],
                 'data': sorted(data.keys()), 'primaryData': sorted(primary.keys()),
                 'secondaryData': sorted(secondary.keys())}, None


def request_one(symbol, protocol, raw_dir):
    cutoff = datetime.fromisoformat(protocol['capture_cutoff_utc'].replace('Z', '+00:00'))
    started = utc_now()
    if started >= cutoff:
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / f'{symbol}.json').write_bytes(b'')
        return {'symbol': symbol, 'request_url': None, 'requested_at_utc': iso_utc(started),
                'completed_at_utc': iso_utc(started), 'http_status': None,
                'error': 'cutoff_reached_before_request', 'body_bytes': 0,
                'body_sha256': sha_bytes(b''), 'headers': {}, 'body_path': f'raw/{symbol}.json'}
    url = protocol['route_template'].format(symbol=symbol)
    request = Request(url, headers={
        'Accept': 'application/json, text/plain, */*',
        'Accept-Language': 'en-US,en;q=0.9',
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36',
        'Referer': 'https://www.nasdaq.com/',
    })
    status = None
    headers = {}
    error = None
    try:
        with urlopen(request, timeout=12) as response:
            status = response.status
            headers = {key.lower(): response.headers.get(key) for key in ('Date', 'Content-Type', 'Last-Modified')}
            payload = response.read(2_000_001)
            if len(payload) > 2_000_000:
                error = 'body_exceeded_2mb'
    except HTTPError as exc:
        status = exc.code
        headers = {key.lower(): exc.headers.get(key) for key in ('Date', 'Content-Type', 'Last-Modified')}
        payload = exc.read(2_000_001)
        error = f'http_error_{status}'
    except (URLError, TimeoutError, OSError) as exc:
        payload = b''
        error = f'{type(exc).__name__}: {exc}'
    completed = utc_now()
    raw_dir.mkdir(parents=True, exist_ok=True)
    body_path = raw_dir / f'{symbol}.json'
    body_path.write_bytes(payload)
    _, exposed, parse_error = fields_at(payload)
    return {'symbol': symbol, 'request_url': url, 'requested_at_utc': iso_utc(started),
            'completed_at_utc': iso_utc(completed), 'http_status': status,
            'error': error or parse_error, 'response_headers': headers,
            'body_bytes': len(payload), 'body_sha256': sha_bytes(payload),
            'body_path': f'raw/{symbol}.json', 'fields_at': exposed}


def fetch_limited(symbols, protocol, scratch, stop_on_block=True):
    raw_dir = scratch / 'raw'
    records = {}
    blocked = False
    symbols_iter = iter(symbols)
    with ThreadPoolExecutor(max_workers=protocol['transport']['max_concurrent']) as pool:
        pending = {}
        for _ in range(protocol['transport']['max_concurrent']):
            try:
                symbol = next(symbols_iter)
            except StopIteration:
                break
            pending[pool.submit(request_one, symbol, protocol, raw_dir)] = symbol
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                submitted = pending.pop(future)
                record = future.result()
                if record['symbol'] != submitted:
                    raise ValueError('Request/response symbol mismatch')
                records[submitted] = record
                if record['http_status'] in protocol['transport']['stop_on_status']:
                    blocked = True
            if blocked and stop_on_block:
                continue
            for _ in range(len(done)):
                try:
                    symbol = next(symbols_iter)
                except StopIteration:
                    break
                pending[pool.submit(request_one, symbol, protocol, raw_dir)] = symbol
    return records, blocked


def parse_quote(record, payload, protocol, reference):
    obj, extracted, parse_error = fields_at(payload)
    data = as_dict(obj.get('data'))
    status = as_dict(obj.get('status'))
    primary = as_dict(data.get('primaryData'))
    secondary = as_dict(data.get('secondaryData'))
    sec_close = money(secondary.get('lastSalePrice'))
    sec_change = money(secondary.get('netChange'))
    pri_close = money(primary.get('lastSalePrice'))
    pri_change = money(primary.get('netChange'))
    implied = sec_close - sec_change if sec_close is not None and sec_change is not None else None
    expected = protocol['required_validity']
    checks = {
        'http_200': record['http_status'] == 200,
        'parseable_json': parse_error is None,
        'symbol_match': data.get('symbol') == record['symbol'],
        'rCode_200': status.get('rCode') == expected['status_rCode'],
        'assetclass_STOCKS': data.get('assetClass') == expected['assetClass'],
        'marketStatus_After-Hours': data.get('marketStatus') == expected['marketStatus'],
        'secondary_timestamp_exact': secondary.get('lastTradeTimestamp') == expected['secondaryData.lastTradeTimestamp'],
        'positive_secondary_close': sec_close is not None and sec_close > 0,
        'valid_secondary_net_change': sec_change is not None,
        'positive_implied_previous_close': implied is not None and implied > 0,
    }
    reasons = [key for key, value in checks.items() if not value]
    difference = implied - reference if implied is not None else None
    relative = Fraction(abs(difference)) / Fraction(reference) if difference is not None else None
    primary_direction = direction(pri_close - reference) if pri_close is not None and pri_close > 0 else None
    secondary_direction = direction(sec_close - reference) if sec_close is not None and sec_close > 0 else None
    return {
        'symbol': record['symbol'], 'reference_date': '2026-12-01',
        'official_previous_close_usd': decimal_string(reference),
        'reference_source': 'Nasdaq NOCP' if record['symbol'] != 'DASH' else 'Nasdaq DASH historical daily',
        'is_valid': not reasons, 'invalid_reasons': reasons,
        'http_status': record['http_status'], 'rCode': status.get('rCode'),
        'assetClass': data.get('assetClass'), 'marketStatus': data.get('marketStatus'),
        'companyName': data.get('companyName'), 'stockType': data.get('stockType'), 'exchange': data.get('exchange'),
        'secondary_timestamp': secondary.get('lastTradeTimestamp'),
        'secondary_close_usd': decimal_string(sec_close), 'secondary_net_change_usd': decimal_string(sec_change),
        'secondary_percentage_change': secondary.get('percentageChange'),
        'secondary_delta_indicator': secondary.get('deltaIndicator'),
        'secondary_is_real_time': secondary.get('isRealTime'),
        'secondary_bid_price': secondary.get('bidPrice'), 'secondary_ask_price': secondary.get('askPrice'),
        'secondary_bid_size': secondary.get('bidSize'), 'secondary_ask_size': secondary.get('askSize'),
        'secondary_volume': secondary.get('volume'),
        'implied_previous_close_usd': decimal_string(implied),
        'implied_minus_official_usd': decimal_string(difference),
        'absolute_difference_usd': decimal_string(abs(difference)) if difference is not None else '',
        'relative_difference_bps_exact': fraction_string(relative * 10000) if relative is not None else '',
        'secondary_currency': secondary.get('currency'),
        'primary_last_sale_price': primary.get('lastSalePrice'), 'primary_net_change': primary.get('netChange'),
        'primary_percentage_change': primary.get('percentageChange'),
        'primary_delta_indicator': primary.get('deltaIndicator'),
        'primary_last_trade_timestamp': primary.get('lastTradeTimestamp'),
        'primary_is_real_time': primary.get('isRealTime'), 'primary_currency': primary.get('currency'),
        'primary_bid_price': primary.get('bidPrice'), 'primary_ask_price': primary.get('askPrice'),
        'primary_bid_size': primary.get('bidSize'), 'primary_ask_size': primary.get('askSize'),
        'primary_volume': primary.get('volume'),
        'primary_direction_vs_dec01': primary_direction,
        'secondary_direction_vs_dec01': secondary_direction,
        'direction_changed_by_primary_substitution': (primary_direction != secondary_direction)
            if primary_direction is not None and secondary_direction is not None else None,
        'raw_sha256': record['body_sha256'], 'raw_bytes': record['body_bytes'],
        'requested_at_utc': record['requested_at_utc'], 'completed_at_utc': record['completed_at_utc'],
        'server_date': (record.get('response_headers') or {}).get('date'),
        'content_type': (record.get('response_headers') or {}).get('content-type'),
        'field_names': extracted,
    }


def direction(value):
    return 'up' if value > 0 else 'down' if value < 0 else 'tie'


def compute_direction_diagnostic(rows):
    complete = [row for row in rows if row.get('is_valid')
                and row['primary_direction_vs_dec01'] is not None
                and row['secondary_direction_vs_dec01'] is not None]
    transitions = {}
    for row in complete:
        key = f"{row['secondary_direction_vs_dec01']}_to_{row['primary_direction_vs_dec01']}"
        transitions[key] = transitions.get(key, 0) + 1
    changed = sum(row['direction_changed_by_primary_substitution'] is True for row in complete)
    primary_ties = sum(row['primary_direction_vs_dec01'] == 'tie' for row in complete)
    secondary_ties = sum(row['secondary_direction_vs_dec01'] == 'tie' for row in complete)
    both_ties = sum(row['primary_direction_vs_dec01'] == row['secondary_direction_vs_dec01'] == 'tie'
                    for row in complete)
    return {'comparable_valid_pairs': len(complete), 'sign_changes': changed,
            'primary_ties': primary_ties, 'secondary_ties': secondary_ties,
            'ties_both': both_ties, 'transition_counts_secondary_to_primary': transitions,
            'method':'Exact Decimal signs of Dec 2 secondary close minus confirmed Dec 1 close versus primary after-hours price minus the same Dec 1 close'}


def build_outputs(protocol, scratch_zip, zip_sha, records, payloads, capture_state):
    roster = load_roster(protocol)
    by_symbol = {item['symbol']: item for item in roster}
    parsed = [parse_quote(records[symbol], payloads[symbol], protocol,
                          by_symbol[symbol]['official_previous_close'])
              for symbol in by_symbol if symbol in records]
    parsed_by_symbol = {row['symbol']: row for row in parsed}
    all_rows = []
    for item in roster:
        row = parsed_by_symbol.get(item['symbol'])
        if row is None:
            row = {'symbol': item['symbol'], 'reference_date': '2026-12-01',
                   'official_previous_close_usd': decimal_string(item['official_previous_close']),
                   'reference_source': item['reference_source'], 'is_valid': False,
                   'invalid_reasons': ['not_attempted'], 'raw_sha256': '', 'raw_bytes': 0}
        all_rows.append(row)
    valid = [row for row in all_rows if row.get('is_valid')]
    pairs = [row for row in all_rows if row.get('implied_previous_close_usd') not in (None, '')]
    mismatches = [row for row in valid if Decimal(row['implied_previous_close_usd']) != Decimal(row['official_previous_close_usd'])]
    max_row = max(pairs, key=lambda row: Fraction(Decimal(row['absolute_difference_usd']))) if pairs else None
    max_relative_row = max(pairs, key=lambda row: Fraction(row['relative_difference_bps_exact'])) if pairs else None
    body_sha = {symbol: records[symbol]['body_sha256'] for symbol in records}
    result = {
        'protocol_sha256': sha_bytes(PROTOCOL_PATH.read_bytes()),
        'scratch_zip': str(scratch_zip), 'scratch_zip_sha256': zip_sha,
        'capture_state': capture_state,
        'roster_count': len(roster), 'attempted_count': len(records), 'valid_count': len(valid),
        'invalid_count': len(all_rows) - len(valid), 'request_records': records,
        'raw_body_sha256_by_symbol': body_sha,
        'reference_comparison': {
            'valid_pairs_compared': len(valid), 'pairs_with_parseable_inferred_previous_close': len(pairs),
            'exact_mismatch_count': len(mismatches),
            'mismatches': [{'symbol': row['symbol'],
                'implied_previous_close_usd': row['implied_previous_close_usd'],
                'official_previous_close_usd': row['official_previous_close_usd'],
                'difference_usd': row['implied_minus_official_usd'],
                'relative_difference_bps_exact': row['relative_difference_bps_exact']}
                for row in mismatches],
            'maximum_absolute_difference': None if max_row is None else {
                'symbol': max_row['symbol'], 'difference_usd': max_row['absolute_difference_usd'],
                'implied_previous_close_usd': max_row['implied_previous_close_usd'],
                'official_previous_close_usd': max_row['official_previous_close_usd']},
            'maximum_relative_difference_bps': None if max_relative_row is None else {
                'symbol': max_relative_row['symbol'], 'relative_difference_bps_exact': max_relative_row['relative_difference_bps_exact'],
                'difference_usd': max_relative_row['absolute_difference_usd']},
            'possible_adjusted_metric_caveat':'secondaryData.netChange may not be a raw nominal close-to-close change; mismatches are diagnostic, not proof of quote error'
        },
        'primary_afterhours_sign_diagnostic': compute_direction_diagnostic(all_rows),
        'limitations':['Retrospective daily estimate at the recorded capture time',
            'Not NOCP evidence, not execution price or condition, and quote-field point-in-time semantics are unknown',
            'The existing 150x231 source-price series is unchanged'],
    }
    csv_fields = [
        'symbol','reference_date','official_previous_close_usd','reference_source','is_valid','invalid_reasons',
        'http_status','rCode','assetClass','marketStatus','companyName','stockType','exchange',
        'secondary_timestamp','secondary_close_usd','secondary_net_change_usd','secondary_percentage_change',
        'secondary_delta_indicator','secondary_is_real_time','secondary_bid_price','secondary_ask_price',
        'secondary_bid_size','secondary_ask_size','secondary_volume','implied_previous_close_usd',
        'implied_minus_official_usd','absolute_difference_usd','relative_difference_bps_exact','secondary_currency',
        'primary_last_sale_price','primary_net_change','primary_percentage_change','primary_delta_indicator','primary_last_trade_timestamp',
        'primary_is_real_time','primary_currency','primary_bid_price','primary_ask_price','primary_volume',
        'primary_bid_size','primary_ask_size',
        'primary_direction_vs_dec01','secondary_direction_vs_dec01','direction_changed_by_primary_substitution',
        'raw_sha256','raw_bytes','requested_at_utc','completed_at_utc','server_date','content_type'
    ]
    return result, csv_fields, all_rows


def write_zip(scratch, records):
    scratch.mkdir(parents=True, exist_ok=True)
    receipt_path = scratch / 'receipt.json'
    receipt = {'protocol_sha256': sha_bytes(PROTOCOL_PATH.read_bytes()), 'records': records}
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    archive_path = Path(json.loads(PROTOCOL_PATH.read_bytes())['scratch_archive'])
    with ZipFile(archive_path, 'w', compression=ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(receipt_path, 'receipt.json')
        raw_dir = scratch / 'raw'
        for symbol in sorted(records):
            source = raw_dir / f'{symbol}.json'
            if source.exists():
                archive.write(source, f'raw/{symbol}.json')
    return archive_path, sha_file(archive_path)


def parse_archive(archive_path, expected_zip_sha, protocol_sha):
    if sha_file(archive_path) != expected_zip_sha:
        raise ValueError('Scratch ZIP SHA-256 differs')
    with ZipFile(archive_path) as archive:
        receipt = json.loads(archive.read('receipt.json'))
        if receipt['protocol_sha256'] != protocol_sha:
            raise ValueError('Scratch receipt protocol SHA differs')
        records = receipt['records']
        payloads = {}
        for symbol, record in records.items():
            name = record['body_path']
            payload = archive.read(name)
            if len(payload) != record['body_bytes'] or sha_bytes(payload) != record['body_sha256']:
                raise ValueError(f'Raw quote body differs: {symbol}')
            _, _, parse_error = fields_at(payload)
            if record.get('http_status') == 200 and not parse_error:
                payloads[symbol] = payload
            else:
                payloads[symbol] = payload
    return records, payloads


def snapshot(protocol):
    scratch_zip = Path(protocol['scratch_archive'])
    scratch = scratch_zip.parent
    if scratch_zip.exists() or (scratch / 'receipt.json').exists() or (scratch / 'raw').exists():
        raise SystemExit('Scratch snapshot already exists; refusing a second network pass')
    roster = load_roster(protocol)
    symbols = [item['symbol'] for item in roster]
    pilot_symbols = protocol['roster']['pilot_symbols']
    if symbols[:4] != pilot_symbols or len(pilot_symbols) != 4:
        raise ValueError('Pilot must be the first four frozen roster symbols')
    if utc_now() >= datetime.fromisoformat(protocol['capture_cutoff_utc'].replace('Z', '+00:00')):
        raise SystemExit('Capture cutoff has passed')
    pilot, blocked = fetch_limited(pilot_symbols, protocol, scratch)
    pilot_available = not blocked and len(pilot) == 4
    references = {row['symbol']: row['official_previous_close'] for row in roster}
    for symbol in pilot_symbols:
        record = pilot.get(symbol)
        payload = (scratch / 'raw' / f'{symbol}.json').read_bytes() if record else b''
        if not record or not parse_quote(record, payload, protocol, references[symbol])['is_valid']:
            pilot_available = False
    records = dict(pilot)
    capture_state = 'pilot_complete'
    if pilot_available:
        remaining = symbols[4:]
        bulk, bulk_blocked = fetch_limited(remaining, protocol, scratch)
        records.update(bulk)
        capture_state = 'blocked_on_401_403_429' if bulk_blocked else 'completed' if len(records) == len(symbols) else 'incomplete'
    elif blocked:
        capture_state = 'blocked_on_401_403_429_during_pilot'
    else:
        capture_state = 'pilot_not_valid; bulk_not_started'
    archive_path, archive_sha = write_zip(scratch, records)
    records, payloads = parse_archive(archive_path, archive_sha, sha_bytes(PROTOCOL_PATH.read_bytes()))
    result, csv_fields, rows = build_outputs(protocol, archive_path, archive_sha, records, payloads, capture_state)
    RESULT_JSON.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    with RESULT_CSV.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=csv_fields, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            csv_row = {key: row.get(key, '') for key in csv_fields}
            csv_row['invalid_reasons'] = ';'.join(row.get('invalid_reasons', []))
            writer.writerow(csv_row)
    print(json.dumps({'capture_state':capture_state,'attempted':len(records),'valid':result['valid_count'],
                      'zip_sha256':archive_sha},sort_keys=True))


def check(protocol, archive_override=None):
    scratch_zip = Path(protocol['scratch_archive'])
    archive_path = Path(archive_override) if archive_override else scratch_zip
    expected = json.loads(RESULT_JSON.read_bytes())
    records, payloads = parse_archive(archive_path, expected['scratch_zip_sha256'], sha_bytes(PROTOCOL_PATH.read_bytes()))
    state = expected['capture_state']
    result, csv_fields, rows = build_outputs(protocol, scratch_zip, expected['scratch_zip_sha256'], records, payloads, state)
    expected_csv = StringIO(newline='')
    writer = csv.DictWriter(expected_csv, fieldnames=csv_fields, extrasaction='ignore')
    writer.writeheader()
    for row in rows:
        csv_row = {key: row.get(key, '') for key in csv_fields}
        csv_row['invalid_reasons'] = ';'.join(row.get('invalid_reasons', []))
        writer.writerow(csv_row)
    if json.dumps(result, indent=2, sort_keys=True) + '\n' != RESULT_JSON.read_text():
        raise SystemExit('results.json differs')
    with RESULT_CSV.open(newline='') as stored_csv:
        stored_csv_text = stored_csv.read()
    if expected_csv.getvalue() != stored_csv_text:
        raise SystemExit('results.csv differs')
    print('results.json/results.csv: OK (offline)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--snapshot', action='store_true', help='Perform the single frozen network pass')
    group.add_argument('--check', action='store_true', help='Verify frozen artifacts offline')
    parser.add_argument('--archive', type=Path, help='Raw ZIP to verify against results.json SHA-256')
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL_PATH.read_bytes())
    load_roster(protocol)
    if args.snapshot:
        if args.archive:
            parser.error('--archive is supported only with --check')
        snapshot(protocol)
    else:
        check(protocol, args.archive)


if __name__ == '__main__':
    main()
