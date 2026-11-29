#!/usr/bin/env python3
"""Deterministic replay of the frozen pre-LOC Nasdaq data-coverage protocol."""
import csv
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / 'auction_itch_development' / 'verification.json'
CONTROL = HERE.parent / 'auction_itch_imbalance' / 'verification.json'
SHA = 'ef03df46a27e6bda4dead017f84c2e3979df7211f02c7868b51d53fceb99c689'
SIZE = 3524013057
CUTS = ('at_1555', 'at_155730', 'at_155755', 'at_155759', 'before_155800', 'at_155955', 'last_before_q')
FIELDS = ('time_ns', 'paired_shares', 'imbalance_shares', 'direction', 'reference_price_raw_1e4',
          'ns_before_q', 'reference_minus_q_price_raw_1e4', 'paired_minus_q_shares')


def frac(value):
    return str((Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP))


def metric(values):
    values = sorted(values)
    if not values:
        return {'n': 0, 'median': None, 'p95_nearest_rank': None}
    n = len(values)
    median = values[n//2] if n % 2 else (values[n//2 - 1] + values[n//2]) / 2
    return {'n': n, 'median': frac(median), 'p95_nearest_rank': frac(values[(95*n + 99)//100 - 1])}


def ratio(count, denominator):
    return {'count': count, 'denominator': denominator,
            'share': frac(Fraction(count, denominator)) if denominator else None}


def decode(line):
    raw = line.rstrip('\n').split(',')
    if len(raw) != 47 or raw[0] != 'Q':
        raise ValueError('unexpected Q output format')
    symbol = bytes.fromhex(raw[2]).decode('ascii').rstrip()
    row = {'locate': int(raw[1]), 'symbol': symbol, 'directory_seen': int(raw[3]),
           'market_category': chr(int(raw[4])) if int(raw[4]) else '',
           'authenticity': chr(int(raw[5])) if int(raw[5]) else '',
           'q_time_ns': int(raw[6]), 'q_shares': int(raw[7]), 'q_price_raw_1e4': int(raw[8]),
           'q_match_id': raw[9], 'q_broken': int(raw[10]), 'ties_before_q': int(raw[11])}
    for k, name in enumerate(CUTS):
        vals = raw[12 + 5*k: 17 + 5*k]
        if vals[0] == '':
            row[name] = None
            continue
        time, paired, imbalance, side, reference = map(int, vals)
        row[name] = {'time_ns': time, 'paired_shares': paired, 'imbalance_shares': imbalance,
                     'direction': chr(side), 'reference_price_raw_1e4': reference,
                     'ns_before_q': row['q_time_ns'] - time,
                     'reference_minus_q_price_raw_1e4': reference - row['q_price_raw_1e4'],
                     'paired_minus_q_shares': paired - row['q_shares']}
    return row


def check_controls(rows):
    old = json.loads(CONTROL.read_text())
    for expected in old['symbols']:
        q = expected['q']
        candidates = [r for r in rows if r['symbol'] == expected['symbol'] and r['q_match_id'] == q['match_id']]
        if len(candidates) != 1:
            raise ValueError('control Q match count')
        row = candidates[0]
        if (row['locate'], row['q_time_ns'], row['q_shares'], row['q_price_raw_1e4']) != (expected['locate'], q['time_ns'], q['shares'], q['price_raw_1e4']):
            raise ValueError('control Q differs')
        for key in ('at_1555', 'at_155955', 'last_before_q'):
            want, found = expected[key], row[key]
            if want is None or found is None:
                if want != found:
                    raise ValueError('control missing snapshot differs')
            elif any(found[field] != want[field] for field in FIELDS):
                raise ValueError('control snapshot differs: {} {}'.format(row['symbol'], key))


def summarize(positive):
    output = {}
    for name in CUTS:
        present = [r for r in positive if r[name] is not None]
        pairs = [r for r in present if r[name]['reference_price_raw_1e4'] > 0]
        price_errors = [Fraction(abs(r[name]['reference_minus_q_price_raw_1e4'])*10000, r['q_price_raw_1e4']) for r in pairs]
        volume_errors = [Fraction(abs(r[name]['paired_minus_q_shares']), r['q_shares']) for r in present]
        output[name] = {
            'available_i': ratio(len(present), len(positive)),
            'reference_price_match': ratio(sum(r[name]['reference_minus_q_price_raw_1e4'] == 0 for r in pairs), len(pairs)),
            'paired_volume_match': ratio(sum(r[name]['paired_minus_q_shares'] == 0 for r in present), len(present)),
            'both_match': ratio(sum(r[name]['reference_minus_q_price_raw_1e4'] == 0 and r[name]['paired_minus_q_shares'] == 0 for r in pairs), len(pairs)),
            'absolute_price_error_bps': metric(price_errors),
            'absolute_price_error_gt_5bps': ratio(sum(x > 5 for x in price_errors), len(price_errors)),
            'absolute_volume_relative_error': metric(volume_errors),
            'absolute_volume_error_gt_10pct': ratio(sum(x > Fraction(1, 10) for x in volume_errors), len(volume_errors)),
            'zero_reference_not_price_pair': len(present)-len(pairs),
            'zero_paired_observed': sum(r[name]['paired_shares'] == 0 for r in present),
        }
    return output


def csv_bytes(rows):
    out = io.StringIO(newline='')
    writer = csv.writer(out, lineterminator='\n')
    base = ('symbol', 'locate', 'market_category', 'authenticity', 'q_time_ns', 'q_shares', 'q_price_raw_1e4', 'q_match_id', 'q_broken', 'q_status', 'ties_before_q')
    writer.writerow(list(base) + [name + '_' + field for name in CUTS for field in FIELDS])
    for row in rows:
        line = [row[key] for key in base]
        for name in CUTS:
            item = row[name]
            line.extend([item[field] for field in FIELDS] if item is not None else [''] * len(FIELDS))
        writer.writerow(line)
    return out.getvalue().encode('ascii')


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: python3 run.py /path/to/archive.gz /path/to/selected.csv.gz')
    source, output = map(Path, sys.argv[1:])
    if source.resolve() == output.resolve() or source.stat().st_size != SIZE:
        raise ValueError('source size or output path invalid')
    sha = hashlib.sha256()
    with source.open('rb') as stream:
        for block in iter(lambda: stream.read(8*1024*1024), b''):
            sha.update(block)
    if sha.hexdigest() != SHA:
        raise ValueError('archive SHA mismatch')
    previous = json.loads(OLD.read_text())['primary_itch']
    if previous['archive_sha256'] != SHA or previous['archive_bytes'] != SIZE:
        raise ValueError('previous archive receipt mismatch')
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        executable = Path(tmp) / 'extract'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(HERE/'extract.c'), '-lz', '-o', str(executable)], check=True)
        p = subprocess.run([str(executable), str(source)], text=True, stdout=subprocess.PIPE, check=True)
    lines = p.stdout.splitlines()
    m = lines[0].split(',')
    if len(m) != 8 or m[0] != 'M':
        raise ValueError('invalid metadata')
    records, byte_count, qall, qclose, ball, starts, ends = map(int, m[1:])
    all_q = [decode(line) for line in lines[1:]]
    oldcov, framing = previous['coverage'], previous['framing']
    if (records, byte_count, qall, qclose, ball, starts, ends) != (framing['messages'], framing['decompressed_bytes'], oldcov['Q_all'], oldcov['Q_closing_C'], oldcov['B_all'], framing['system_start_O'], framing['system_end_C']):
        raise ValueError('old overall counters differ')
    if len(all_q) != qclose:
        raise ValueError('cross count differs')
    broken = [r for r in all_q if r['q_broken']]
    missing = [r for r in all_q if not r['q_broken'] and not r['directory_seen']]
    not_listed = [r for r in all_q if not r['q_broken'] and r['directory_seen'] and r['market_category'] not in ('Q', 'G', 'S')]
    not_prod = [r for r in all_q if not r['q_broken'] and r['directory_seen'] and r['market_category'] in ('Q', 'G', 'S') and r['authenticity'] != 'P']
    selected = [r for r in all_q if not r['q_broken'] and r['directory_seen'] and r['market_category'] in ('Q', 'G', 'S') and r['authenticity'] == 'P']
    selected.sort(key=lambda r: (r['locate'], r['q_time_ns'], int(r['q_match_id'])))
    for r in selected:
        r['q_status'] = 'positive' if r['q_price_raw_1e4'] > 0 and r['q_shares'] > 0 else 'zero_price_or_volume'
    positive = [r for r in selected if r['q_status'] == 'positive']
    zeros = [r for r in selected if r['q_status'] != 'positive']
    observed_counts = (len(broken), len(missing), len(not_listed), len(not_prod), len(selected), len({r['locate'] for r in selected}), len(zeros), len(positive))
    expected_counts = (oldcov['closing_matches_broken'], oldcov['closing_missing_directory'], oldcov['closing_not_nasdaq_listed'], oldcov['closing_not_production'], oldcov['nasdaq_listed_production_unbroken_closes'], oldcov['nasdaq_listed_production_unbroken_symbols'], oldcov['nasdaq_listed_production_unbroken_zero_price_or_volume'], 2460)
    if observed_counts != expected_counts:
        raise ValueError('old universe counts differ: {} != {}'.format(observed_counts, expected_counts))
    check_controls(selected)
    duplicate_locates = sorted(loc for loc in {r['locate'] for r in selected} if sum(r['locate'] == loc for r in selected) > 1)
    plain = csv_bytes(selected)
    compressed = io.BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode='wb', filename='', mtime=0, compresslevel=9) as gz:
        gz.write(plain)
    gz_bytes = compressed.getvalue()
    result = {
        'source': {'date': '2019-12-30', 'archive_bytes': SIZE, 'archive_sha256': SHA},
        'checks': {'records': records, 'uncompressed_bytes': byte_count, 'Q_all': qall, 'Q_closing_C': qclose,
                   'B_all': ball, 'system_start_O': starts, 'system_end_C': ends,
                   'complete_gzip_crc_and_framing': True, 'directory_and_timestamps': True,
                   'prior_totals_match': True, 'four_prior_controls_match': True},
        'cohort': {'listed_production_unbroken_q': len(selected), 'distinct_locates': len({r['locate'] for r in selected}),
                   'duplicate_q_locates': duplicate_locates, 'positive_q': len(positive),
                   'zero_price_or_volume_q': len(zeros),
                   'zero_price_q': sum(r['q_price_raw_1e4']==0 for r in zeros),
                   'zero_volume_q': sum(r['q_shares']==0 for r in zeros),
                   'both_zero_q': sum(r['q_price_raw_1e4']==0 and r['q_shares']==0 for r in zeros),
                   'q_rows_with_equal_i_timestamps_before_q': sum(r['ties_before_q']>0 for r in selected),
                   'equal_i_timestamp_pairs_summed_per_q_row': sum(r['ties_before_q'] for r in selected)},
        'snapshot_metrics_positive_q': summarize(positive),
        'table': {'format': 'gzip CSV', 'rows': len(selected), 'sha256_compressed': hashlib.sha256(gz_bytes).hexdigest(),
                  'sha256_uncompressed': hashlib.sha256(plain).hexdigest()},
        'quantile_rule': 'median is the mean of the middle pair if even; p95 is nearest rank ceil(0.95*n)',
        'selection_scope': 'Q positive price and volume is used only for ex post source evaluation, not advance selection',
    }
    output.write_bytes(gz_bytes)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
