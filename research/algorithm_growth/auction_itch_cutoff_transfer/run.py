#!/usr/bin/env python3
"""Replay the frozen 2019 source measurement on 2020-01-30."""
from collections import Counter
import gzip
import hashlib
import io
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BASE = HERE.parent/'auction_itch_cutoff_coverage'
spec = importlib.util.spec_from_file_location('itch_coverage_model', BASE/'run.py')
model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(model)
CUTS, decode, summarize, csv_bytes = model.CUTS, model.decode, model.summarize, model.csv_bytes

EXPECTED = {
    'extract.c': '23d097e710730feed63bb778adab837874f83eb0091d3687aeb5423d91894a62',
    'run.py': '6d703b314d7c55ec7f6813f5f56d5a71cacc68f8f0daa0d145ba633813aa0017',
    'verify_table.py': '789df1cb5ef067e16e328e6ab11d790c6144d9609fb75a98710b2f06e27b03fb',
    'result.json': '473d2575fbb79793ef3b28900c50aa60b2259ccd6659702caff266466b1644af',
}
URL = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/01302020.NASDAQ_ITCH50.gz'


def sha_path(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(8*1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: python3 run.py /path/to/sample.gz /path/to/selected.csv.gz')
    source, output = map(Path, sys.argv[1:])
    receipt = json.loads((HERE/'input-receipt.json').read_text())
    if (receipt.get('date'), receipt.get('url'), receipt.get('bytes'), receipt.get('etag'), receipt.get('range_responses')) != ('2020-01-30', URL, 5597158940, '"a80f0e8f5d7d51:0"', 84):
        raise ValueError('frozen receipt metadata mismatch')
    if not re.fullmatch('[0-9a-f]{64}', receipt.get('sha256', '')):
        raise ValueError('invalid frozen SHA-256')
    for name, expected in EXPECTED.items():
        if sha_path(BASE/name) != expected:
            raise ValueError('2019 source or result differs: {}'.format(name))
    if source.resolve() == output.resolve() or source.stat().st_size != receipt['bytes'] or sha_path(source) != receipt['sha256']:
        raise ValueError('archive size or SHA-256 mismatch, or unsafe output')
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        executable = Path(tmp)/'extract'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(BASE/'extract.c'), '-lz', '-o', str(executable)], check=True)
        p = subprocess.run([str(executable), str(source)], text=True, stdout=subprocess.PIPE, check=True)
    lines = p.stdout.splitlines()
    m = lines[0].split(',')
    if len(m) != 8 or m[0] != 'M':
        raise ValueError('invalid framing metadata')
    records, byte_count, qall, qclose, ball, starts, ends = map(int, m[1:])
    all_q = [decode(line) for line in lines[1:]]
    if len(all_q) != qclose or starts != 1 or ends != 1:
        raise ValueError('cross or system event counts mismatch')
    broken = [r for r in all_q if r['q_broken']]
    missing = [r for r in all_q if not r['q_broken'] and not r['directory_seen']]
    not_listed = [r for r in all_q if not r['q_broken'] and r['directory_seen'] and r['market_category'] not in ('Q', 'G', 'S')]
    not_prod = [r for r in all_q if not r['q_broken'] and r['directory_seen'] and r['market_category'] in ('Q', 'G', 'S') and r['authenticity'] != 'P']
    selected = [r for r in all_q if not r['q_broken'] and r['directory_seen'] and r['market_category'] in ('Q', 'G', 'S') and r['authenticity'] == 'P']
    if len(broken)+len(missing)+len(not_listed)+len(not_prod)+len(selected) != qclose:
        raise ValueError('Q classification incomplete')
    selected.sort(key=lambda r: (r['locate'], r['q_time_ns'], int(r['q_match_id'])))
    for row in selected:
        row['q_status'] = 'positive' if row['q_price_raw_1e4'] > 0 and row['q_shares'] > 0 else 'zero_price_or_volume'
    positive = [r for r in selected if r['q_status'] == 'positive']
    zeros = [r for r in selected if r['q_status'] != 'positive']
    counts = Counter(r['locate'] for r in selected)
    plain = csv_bytes(selected)
    compressed = io.BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode='wb', filename='', mtime=0, compresslevel=9) as gz:
        gz.write(plain)
    payload = compressed.getvalue()
    metrics = summarize(positive)
    limit = metrics['before_155800']
    both = limit['both_match']
    over = limit['absolute_price_error_gt_5bps']
    if both['denominator'] != over['denominator']:
        raise ValueError('protocol criteria denominators differ')
    result = {
        'source': {'date': receipt['date'], 'url': URL, 'archive_bytes': receipt['bytes'],
                   'etag': receipt['etag'], 'archive_sha256': receipt['sha256'],
                   'publisher_md5_http_status': receipt.get('publisher_md5_http_status')},
        'method_file_sha256': EXPECTED,
        'checks': {'records': records, 'uncompressed_bytes': byte_count, 'Q_all': qall, 'Q_closing_C': qclose,
                   'B_all': ball, 'system_start_O': starts, 'system_end_C': ends,
                   'complete_gzip_crc_and_framing': True, 'directory_and_timestamps': True,
                   'broken_q': len(broken), 'missing_directory_q': len(missing),
                   'not_nasdaq_listed_q': len(not_listed), 'not_production_q': len(not_prod)},
        'cohort': {'listed_production_unbroken_q': len(selected), 'distinct_locates': len(counts),
                   'duplicate_q_locates': sorted(k for k,v in counts.items() if v>1),
                   'positive_q': len(positive), 'zero_price_or_volume_q': len(zeros),
                   'zero_price_q': sum(r['q_price_raw_1e4']==0 for r in zeros),
                   'zero_volume_q': sum(r['q_shares']==0 for r in zeros),
                   'both_zero_q': sum(r['q_price_raw_1e4']==0 and r['q_shares']==0 for r in zeros),
                   'q_rows_with_equal_i_timestamps_before_q': sum(r['ties_before_q']>0 for r in selected),
                   'equal_i_timestamp_pairs_summed_per_q_row': sum(r['ties_before_q'] for r in selected)},
        'snapshot_metrics_positive_q': metrics,
        'protocol_checks_before_155800': {
            'joint_match_less_than_half': {'count': both['count'], 'denominator': both['denominator'],
                                          'met': 2*both['count'] < both['denominator'] if both['denominator'] else None},
            'price_error_gt_5bps_more_than_half': {'count': over['count'], 'denominator': over['denominator'],
                                                  'met': 2*over['count'] > over['denominator'] if over['denominator'] else None}},
        'table': {'format': 'gzip CSV', 'rows': len(selected), 'sha256_compressed': hashlib.sha256(payload).hexdigest(),
                  'sha256_uncompressed': hashlib.sha256(plain).hexdigest()},
        'quantile_rule': 'median is the mean of the middle pair if even; p95 is nearest rank ceil(0.95*n)',
        'selection_scope': 'Q positive price and volume is used only for ex post source evaluation, not advance selection',
    }
    output.write_bytes(payload)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
