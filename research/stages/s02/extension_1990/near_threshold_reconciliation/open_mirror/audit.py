"""Проверка зеркала AAPL 1991-1992 на замороженных окнах S02."""

import argparse
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[5]
FIELDS = ('open', 'hi', 'lo', 'close', 'volume')


def digest(path):
    value = sha256()
    with Path(path).open('rb') as body:
        for block in iter(lambda: body.read(4 * 1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def fraction_text(value):
    return f'{value.numerator}/{value.denominator}'


def decimal_text(value, precision=30):
    with localcontext() as context:
        context.prec = precision
        return str(+value)


def verify_hash(path, expected):
    actual = digest(path)
    if actual != expected:
        raise ValueError(f'SHA-256 mismatch: {path} expected {expected}, got {actual}')
    return actual


def read_provider(receipt, mirror_dir):
    rows = {}
    per_year = {}
    metadata = {}
    for year in ('1991', '1992'):
        path = mirror_dir / f'AAPL_{year}.body'
        expected = receipt['input_sha256'][path.name]
        verify_hash(path, expected)
        book = json.loads(path.read_bytes(), parse_float=Decimal)
        if book['symbol'] != 'AAPL' or str(book['year']) != year or book.get('period') != 'day':
            raise ValueError(f'Unexpected identity/period in {path.name}')
        provenance = book.get('provenance', [])
        metadata[year] = {'symbol': book['symbol'], 'year': str(book['year']),
                          'period': book['period'], 'provenance': provenance,
                          'rows': len(book['prices'])}
        count = 0
        for row in book['prices']:
            day = row['date']
            if day in rows:
                raise ValueError(f'Duplicate provider date: {day}')
            values = tuple(None if field not in row or row[field] is None else Decimal(str(row[field]))
                           for field in FIELDS)
            rows[day] = values
            count += 1
        per_year[year] = count
    if per_year != {'1991': 253, '1992': 254}:
        raise ValueError(f'Unexpected raw annual lengths: {per_year}')
    return rows, metadata


def archive_slice(archive_path, member, identifier, wanted, first, last):
    """Standard-library equivalent of the frozen raw_audit.archive_slice for one PERMNO."""
    result = {}
    with ZipFile(archive_path) as archive:
        info = archive.getinfo(member)
        if info.file_size != 5263006843:
            raise ValueError(f'Unexpected CRSP member size: {info.file_size}')
        with archive.open(member) as binary, TextIOWrapper(binary, encoding='utf-8', newline='') as text:
            reader = csv.reader(text)
            header = next(reader)
            index = {name: header.index(name) for name in (identifier, 'date', 'PRC')}
            for row in reader:
                if row[index[identifier]] not in wanted:
                    continue
                day = row[index['date']]
                if day < first or day > last:
                    continue
                key = (row[index[identifier]], day)
                if key in result:
                    raise ValueError(f'Duplicate CRSP key: {key}')
                raw_price = row[index['PRC']]
                result[key] = Decimal(raw_price) if raw_price else None
    return result


def load_json(path):
    return json.loads(Path(path).read_bytes(), parse_float=Decimal)


def calculate(mirror_dir, crsp_path):
    receipt_bytes = (HERE / 'receipt.json').read_bytes()
    receipt = json.loads(receipt_bytes)
    # Repository revision is provenance; exact upstream input hashes below are the execution gate.
    mirror_receipt = mirror_dir / 'receipt.json'
    verify_hash(mirror_receipt, receipt['mirror']['receipt_sha256'])
    external_receipt = json.loads(mirror_receipt.read_bytes())
    if len(external_receipt) != 9 or len(receipt['mirror']['requests']) != 9:
        raise ValueError('Expected the frozen 9-request receipt')
    for entry in external_receipt:
        ticker, year = entry['ticker'], entry['year']
        body = mirror_dir / f'{ticker}_{year}.body'
        verify_hash(body, entry['sha256'])
        if body.stat().st_size != entry['bytes']:
            raise ValueError(f'Unexpected HTTP body length for {ticker} {year}')
        if ticker == 'AAPL' and year in ('1991', '1992'):
            if entry['status'] != 200:
                raise ValueError(f'Expected AAPL {year} HTTP 200')
        elif ticker in ('CMCSA', 'MAS', 'GWW') and year in ('1991', '1992'):
            if entry['status'] != 404:
                raise ValueError(f'Expected frozen 404 for {ticker} {year}')

    verify_hash(crsp_path, receipt['input_sha256']['crsp_archive'])
    provider, provider_meta = read_provider(receipt, mirror_dir)
    windows = receipt['method']['windows']
    first = windows[0]['first_session']
    last = windows[-1]['signal']
    anchors = archive_slice(crsp_path, receipt['crsp_archive']['member'], 'PERMNO',
                            {receipt['crsp_archive']['permno']}, first, last)

    results = []
    threshold = Fraction(1, 200)
    for window in windows:
        signal, start = window['signal'], window['first_session']
        source = {day: values for day, values in provider.items() if start <= day <= signal}
        anchor = {day: value for (permno, day), value in anchors.items() if permno == receipt['crsp_archive']['permno'] and start <= day <= signal}
        if len(source) != 253 or len(anchor) != 253:
            raise ValueError(f'Expected 253 rows in {signal}: provider={len(source)} CRSP={len(anchor)}')
        if set(source) != set(anchor):
            raise ValueError(f'Provider/CRSP date sets differ in {signal}: provider-only={sorted(set(source)-set(anchor))} CRSP-only={sorted(set(anchor)-set(source))}')
        coherent = 0
        positive_anchors = 0
        fails = []
        invalid_ohlcv = []
        errors = []
        for day in sorted(source):
            opening, high, low, close, volume = source[day]
            crsp = anchor[day]
            candle = (opening, high, low, close, volume)
            if all(value is not None and value > 0 for value in candle) and low <= min(opening, close) <= max(opening, close) <= high:
                coherent += 1
            else:
                invalid_ohlcv.append({'date': day,
                    'missing_or_nonpositive_fields': [field for field, value in zip(FIELDS, candle)
                                                       if value is None or value <= 0],
                    'values': {field: None if value is None else str(value)
                               for field, value in zip(FIELDS, candle)}})
            if crsp is not None and crsp > 0:
                positive_anchors += 1
            if crsp is None or crsp <= 0:
                raise ValueError(f'Nonpositive or missing CRSP PRC: {day} {crsp}')
            relative = Fraction(abs(close - crsp)) / Fraction(crsp)
            errors.append((relative, day, close, crsp))
            if relative > threshold:
                fails.append({'date': day, 'source_close': str(close), 'crsp_prc': str(crsp),
                              'relative_error_percent_exact': fraction_text(relative * 100)})
        if positive_anchors != 253:
            raise ValueError(f'Positive CRSP PRC count differs: {signal}')
        max_error, max_day, max_close, max_crsp = max(errors)
        results.append({
            'signal': signal, 'first_session': start, 'provider_rows': len(source),
            'crsp_positive_prc_rows': positive_anchors, 'coherent_ohlcv_rows': coherent,
            'incoherent_ohlcv_rows': invalid_ohlcv,
            'matched_date_sets': True, 'close_errors_over_0_50_percent': len(fails),
            'failing_rows': fails,
            'maximum_relative_close_error': {'date': max_day, 'provider_close': str(max_close),
                'crsp_prc': str(max_crsp), 'percent_exact': fraction_text(max_error * 100),
                'percent_decimal': decimal_text(Decimal(max_error.numerator) / Decimal(max_error.denominator) * 100)},
            'passes_numeric_strict_threshold': len(fails) == 0,
            'passes_single_origin_requirement': False,
            'strict_admission_increase_supported': False,
            'reason': 'Mirror payload declares Yahoo and legacy together and has no row-level provenance; one-source OHLCV cannot be established'
        })

    prior = load_json(ROOT / 'research/stages/s02/extension_1990/near_threshold_reconciliation/threshold_sensitivity/result.json')
    prior_eodhd = load_json(ROOT / 'research/stages/s02/extension_1990/eodhd_aapl/result.json')
    if digest(ROOT / 'research/stages/s02/extension_1990/near_threshold_reconciliation/threshold_sensitivity/result.json') != receipt['input_sha256']['prior_threshold_result']:
        raise ValueError('Frozen previous threshold result hash differs')
    if digest(ROOT / 'research/stages/s02/extension_1990/eodhd_aapl/result.json') != receipt['input_sha256']['prior_eodhd_result']:
        raise ValueError('Frozen previous EODHD result hash differs')
    if digest(ROOT / 'research/stages/s02/extension_1990/near_threshold_reconciliation/threshold_sensitivity/remaining_after_kibot.csv') != receipt['input_sha256']['dated_candidate_identity']:
        raise ValueError('Frozen dated candidate identity hash differs')
    identity = next((row for row in prior['selected_windows'] if row['symbol'] == 'AAPL' and row['signal'] == '1992-09-30'), None)
    if not identity or identity['permno'] != 14593 or identity['source'] != 'EODHD':
        raise ValueError('Previously dated AAPL/PERMNO 14593 candidate differs')
    eodhd = prior_eodhd['windows']['1992-09-30']
    if eodhd['price_mismatches'] != [{'session': '1992-07-10', 'restored_close': Decimal('45.752'),
                                     'crsp_close': Decimal('46.0'), 'relative_error': Decimal('0.005391304348')}]:
        raise ValueError('Previously checked EODHD AAPL mismatch differs')

    request_summary = {'request_count': 9, 'aapl_1991_1992_http_200': 2,
                       'unavailable_ticker_year_404': 6, 'unavailable': ['CMCSA/1991','CMCSA/1992',
                       'MAS/1991','MAS/1992','GWW/1991','GWW/1992'],
                       'extra_aapl_2024_http_200': 1}
    return {
        'receipt_sha256': sha256(receipt_bytes).hexdigest(),
        'repo_revision': receipt['repo_revision'],
        'crsp_archive_sha256': receipt['input_sha256']['crsp_archive'],
        'crsp_rows_scanned': 'PERMNO 14593, 1991-07-02 through 1992-09-30; positive PRC required',
        'mirror': {'request_summary': request_summary, 'provider_metadata_by_year': provider_meta,
                   'provenance_is_single_source': False,
                   'provenance_limitation': 'Both Yahoo and legacy are named at payload level; no per-row attribution is supplied'},
        'identity': {'dated_candidate_signal': identity['signal'], 'symbol': identity['symbol'],
                     'permno': identity['permno'], 'matches_previous_eodhd_aapl_record': True,
                     'crsp_archive_has_security_name_history': False,
                     'limitation': 'Daily archive confirms PERMNO prices, not a dated name/issuer link; the dated AAPL mapping is inherited from the frozen S02 candidate record'},
        'windows': results,
        'previous_eodhd_check': {'signal': '1992-09-30', 'valid_bars': eodhd['valid_bars'],
             'passing_sessions': eodhd['matched_sessions'], 'exception_date': '1992-07-10',
             'eodhd_close': '45.752', 'crsp_prc': '46.0',
             'relative_error_percent_exact': fraction_text((Fraction(Decimal('0.248')) / Fraction(Decimal('46'))) * 100),
             'difference_from_open_mirror_close': '0.002'},
        'strict_increase': False,
        'unavailable_attempts': {'attempts': 6, 'status': 404, 'network_retries_performed': 0,
             'unblock_condition': receipt['attempts_and_unblock']['unblock_when']}
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mirror-dir', type=Path, required=True, help='Directory with the frozen HTTP receipt and bodies')
    parser.add_argument('--crsp-archive', type=Path, required=True, help='Frozen CRSP ZIP')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = (json.dumps(calculate(args.mirror_dir, args.crsp_archive), indent=2, sort_keys=True) + '\n').encode()
    target = HERE / 'result.json'
    if args.check:
        if target.read_bytes() != result:
            raise SystemExit('result.json differs')
        print('result.json: OK')
    else:
        target.write_bytes(result)


if __name__ == '__main__':
    main()
