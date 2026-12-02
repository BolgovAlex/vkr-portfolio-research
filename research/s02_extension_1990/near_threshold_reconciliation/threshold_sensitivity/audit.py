"""Reproduce the two S02 width screens from frozen admission and OHLCV receipts."""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def frozen(path, expected):
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != expected:
        raise ValueError(f'Unexpected SHA-256: {path}')
    return payload


def keyed(rows, columns):
    values = {}
    for row in rows:
        key = tuple(row[name] for name in columns)
        if key in values:
            raise ValueError(f'Duplicate key {key}')
        values[key] = row
    return values


def csv_rows(payload):
    return csv.DictReader(StringIO(payload.decode()))


def candidate_keys(protocol, parquet):
    source = protocol['candidate_projection']
    keys = keyed(csv_rows(frozen(HERE / source['file'], source['sha256'])), ('signal', 'permno'))
    if parquet is not None:
        from pyarrow.parquet import read_table

        payload = frozen(parquet, source['source_sha256'])
        rows = read_table(BytesIO(payload), columns=['date', 'permno', 'provider_symbol']).to_pylist()
        if len(rows) != source['source_unique_keys'] or len({(row['date'], row['permno']) for row in rows}) != len(rows):
            raise ValueError('The full Parquet candidate keys differ')
        projected = {(row['date'].date().isoformat(), str(int(row['permno']))): row['provider_symbol'] or ''
                     for row in rows if row['date'].date().isoformat() in protocol['signals']}
        if projected != {key: row['provider_symbol'] for key, row in keys.items()}:
            raise ValueError('The two-date projection differs from the original candidate file')
    return keys


def baseline_counts(protocol, coverage, candidates, kibot, yahoo, issuer, apple):
    baseline, unadmitted = {}, set()
    for day in protocol['signals']:
        row = coverage[day,]
        remaining = {key for key in candidates if key[0] == day}
        added_kibot = {key for key in kibot if key[0] == day}
        added_yahoo = {key for key in yahoo if key[0] == day}
        issuer_window = issuer['windows'][day]
        issuer_rows = issuer_window['tested']
        added_issuer = {(day, str(issuer_rows[symbol]['permno'])) for symbol in issuer_window['added']}
        apple_window = apple['windows'].get(day)
        added_apple = {(day, str(apple['permno']))} if apple_window and apple_window['added_aapl'] else set()
        old_count = int(row['early_candle_after_yahoo_1996'])
        with_kibot = old_count + len(added_kibot)
        with_yahoo = with_kibot + len(added_yahoo)
        with_issuer = with_yahoo + len(added_issuer)
        final = with_issuer + len(added_apple)
        counts = (with_kibot, with_yahoo, with_issuer, final)
        fields = ('early_candle_after_kibot', 'early_candle_after_yahoo_symbols',
                  'early_candle_after_issuer_lookup', 'early_candle_after_eodhd')
        if counts != tuple(int(row[field]) for field in fields):
            raise ValueError(f'Baseline overlays differ from the admission map: {day}')
        if (len(remaining) != int(row['early_candle_members']) - with_kibot
            or remaining & added_kibot or not added_yahoo <= remaining
            or not added_issuer <= remaining - added_yahoo
            or not added_apple <= remaining - added_yahoo - added_issuer
            or issuer_window['before'] != with_yahoo or issuer_window['after'] != with_issuer
            or any(issuer_rows[symbol]['matched_sessions'] != protocol['window_sessions']
                   for symbol in issuer_window['added'])
            or (apple_window and (apple_window['before'], apple_window['after']) != (with_issuer, final))):
            raise ValueError(f'Admission count or issue membership differs: {day}')
        open_keys = remaining - added_yahoo - added_issuer - added_apple
        if len(open_keys) != int(row['early_candle_members']) - final:
            raise ValueError(f'Remaining issue count differs: {day}')
        baseline[day] = {'members': int(row['early_candle_members']), 'after_kibot': with_kibot,
                         'after_yahoo': with_yahoo, 'after_issuer': with_issuer,
                         'strictly_admitted': final, 'unadmitted': len(open_keys)}
        unadmitted.update(open_keys)
    return baseline, unadmitted


def chosen_windows(protocol, candlesticks, apple, candidates, unadmitted):
    days = protocol['window_sessions']
    studies = keyed(candlesticks['windows'], ('symbol', 'permno', 'source'))
    selected = {}
    for candidate in protocol['selected']:
        ticker, permno, source = (candidate[field] for field in ('symbol', 'permno', 'source'))
        for day in candidate['signals']:
            key = (day, str(permno))
            if key in selected or key not in unadmitted or candidates[key]['provider_symbol'] != ticker:
                raise ValueError(f'The selected issue is not a distinct remaining candidate: {key}')
            profile = candlesticks['signals'][day]
            if source == 'EODHD':
                row = apple['windows'][day]
                if (apple['symbol'], apple['permno']) != (ticker, permno) or row['first_session'] != profile['first_session']:
                    raise ValueError(f'Unexpected EODHD identity or calendar: {key}')
                valid, passing = row['valid_bars'], row['matched_sessions']
                failures = [(x['session'], x['restored_close'], x['crsp_close']) for x in row['price_mismatches']]
            else:
                study = studies[ticker, permno, source]
                if study['price_factor_for_comparison'] != 1:
                    raise ValueError(f'Nominal prices are required for the selected source: {key}')
                row = study['windows'][day]
                valid, passing = row['valid_ohlcv'], row['passing_sessions']
                if row['positive_crsp_closes'] != days or not all(x['coherent_ohlcv'] for x in row['failed_sessions']):
                    raise ValueError(f'Missing price anchors or invalid candles: {key}')
                failures = [(x['date'], x['comparison_close'], x['crsp_prc']) for x in row['failed_sessions']]
            if (profile['sessions'], valid, passing, len(failures)) != (days, days, days - 1, 1):
                raise ValueError(f'The selected window is not a complete near-threshold series: {key}')
            [(exception_day, observed, anchor)] = failures
            if not (profile['first_session'] <= exception_day <= day and observed > 0 and anchor > 0):
                raise ValueError(f'The closing price or exception date is invalid: {key}')
            selected[key] = {'signal': day, 'symbol': ticker, 'permno': permno, 'source': source,
                             'first_session': profile['first_session'], 'valid_bars': days,
                             'passing_at_original_threshold': passing, 'exception_session': exception_day,
                             'source_close': str(observed), 'crsp_close': str(anchor),
                             'relative_error_percent': str(abs(observed - anchor) * 100 / anchor)}
    return selected


def calculate(root, parquet=None):
    protocol_bytes = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(protocol_bytes)
    data = {key: frozen(root / name, digest) for key, (name, digest) in protocol['inputs'].items()}
    candles, apple, issuer = (json.loads(data[key], parse_float=Decimal) for key in ('candles', 'eodhd', 'issuer'))
    candidates = candidate_keys(protocol, parquet)
    coverage = keyed(
        (row for row in csv_rows(data['coverage']) if row['early_candle_date'] in protocol['signals']),
        ('early_candle_date',))
    kibot, yahoo = (keyed(csv_rows(data[key]), ('date', 'permno')) for key in ('kibot_added', 'yahoo_added'))
    original = Decimal(protocol['tolerance_percent'][0])
    if {candles['tolerance'], apple['nominal_relative_tolerance'], issuer['nominal_relative_tolerance']} != {original / 100}:
        raise ValueError('The original tolerance differs from the source receipts')
    base, unadmitted = baseline_counts(protocol, coverage, candidates, kibot, yahoo, issuer, apple)
    chosen = chosen_windows(protocol, candles, apple, candidates, unadmitted)
    screen = []
    for tolerance_text in protocol['tolerance_percent']:
        tolerance = Decimal(tolerance_text)
        windows = {}
        for day in protocol['signals']:
            passing = []
            for row in chosen.values():
                actual, anchor = Decimal(row['source_close']), Decimal(row['crsp_close'])
                if row['signal'] == day and abs(actual - anchor) * 100 <= anchor * tolerance:
                    passing.append(row['permno'])
            width = base[day]['strictly_admitted'] + len(passing)
            windows[day] = {'conditional_width': width, 'added_permnos': sorted(passing),
                            'reaches_minimum': width >= protocol['minimum_names']}
        if tolerance == original and any(value['added_permnos'] for value in windows.values()):
            raise ValueError('A selected issue passes the unchanged strict tolerance')
        screen.append({'tolerance_percent': tolerance_text, 'windows': windows})
    return {'protocol_sha256': sha256(protocol_bytes).hexdigest(), 'strict_baseline': base,
            'selected_windows': list(chosen.values()), 'selected_source_sensitivity': screen}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--candidates', type=Path, help='Optionally verify against the original pre-Yahoo Parquet')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    output = (json.dumps(calculate(args.root, args.candidates), indent=2) + '\n').encode()
    if args.check:
        if output != (HERE / 'result.json').read_bytes():
            raise SystemExit('result.json differs')
        print('result.json: OK')
    else:
        (HERE / 'result.json').write_bytes(output)
