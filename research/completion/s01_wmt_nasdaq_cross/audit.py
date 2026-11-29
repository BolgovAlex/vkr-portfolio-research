import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SIZE = 7929915419
URL = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/S120925-v50.txt.gz'


def digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b''):
            sha.update(block)
    return sha.hexdigest()


def roster(path):
    frame = pd.read_parquet(path, columns=['security_id', 'ticker', 'signal_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'], filters=[('signal_date', '==', pd.Timestamp('2025-11-28'))])
    assert len(frame) == 442 and not frame.security_id.duplicated().any() and not frame.ticker.duplicated().any()
    assert frame.security_id.str.fullmatch(r'CUSIP[.][A-Z0-9*@#]{9}').all()
    for column in ('ticker_known_at_utc', 'cusip_known_at_utc'):
        assert frame[column].le(frame.signal_at_utc).all()
    return frame[['security_id', 'ticker']].to_dict('records')


def symbol(value):
    return bytes.fromhex(value).decode('ascii').rstrip()


def summarize(lines, rows):
    directories, locs, crosses, histories, broken = defaultdict(list), defaultdict(list), defaultdict(list), [], set()
    meta = None
    for line in lines:
        a = line.rstrip('\n').split(',')
        if a[0] == 'M':
            assert meta is None
            meta = dict(zip(('records', 'uncompressed_bytes', 'all_q', 'closing_q', 'broken_messages', 'system_open', 'system_close'), map(int, a[1:])))
        elif a[0] == 'R':
            item = {'seq': int(a[1]), 'locate': int(a[2]), 'time_ns_et': int(a[3]), 'symbol': symbol(a[4]), 'category': chr(int(a[5])), 'authenticity': chr(int(a[6]))}
            directories[item['symbol']].append(item); locs[item['locate']].append(item)
        elif a[0] == 'H':
            histories.append({'seq': int(a[1]), 'locate': int(a[2]), 'time_ns_et': int(a[3]), 'symbol': symbol(a[4]), 'state': chr(int(a[5])), 'reason': bytes.fromhex(a[6]).decode('ascii').rstrip()})
        elif a[0] == 'Q':
            item = {'seq': int(a[1]), 'locate': int(a[2]), 'time_ns_et': int(a[3]), 'symbol': symbol(a[4]), 'shares': int(a[5]), 'price_raw_1e4_usd': int(a[6]), 'match': int(a[7])}
            crosses[item['locate']].append(item)
        elif a[0] == 'B':
            broken.add(int(a[2]))
        else:
            raise ValueError('unknown parsed row')
    assert meta is not None and meta['system_open'] == meta['system_close'] == 1
    out = []
    for row in rows:
        ds = directories[row['ticker']]
        item = dict(row)
        if not ds:
            item.update(directory_status='missing_R', cross_status='unknown_no_R')
        elif len(ds) != 1 or len(locs[ds[0]['locate']]) != 1:
            item.update(directory_status='ambiguous_R', cross_status='unknown_ambiguous_R', directory=ds)
        else:
            d = ds[0]; qs = crosses[d['locate']]
            item.update(directory_status='unique_R', directory=d)
            if any(q['symbol'] != row['ticker'] or q['seq'] <= d['seq'] for q in qs):
                item['cross_status'] = 'unknown_Q_link_conflict'
            else:
                valid = [dict(q, broken=q['match'] in broken) for q in qs]
                item['closing_crosses'] = valid
                if not valid: item['cross_status'] = 'no_Q'
                elif any(not q['broken'] and q['price_raw_1e4_usd'] > 0 and q['shares'] > 0 for q in valid): item['cross_status'] = 'positive_unbroken_Q'
                elif all(q['broken'] for q in valid): item['cross_status'] = 'only_broken_Q'
                else: item['cross_status'] = 'zero_price_or_shares_Q'
        out.append(item)
    wmt = next(x for x in out if x['ticker'] == 'WMT')
    assert wmt['security_id'] == 'CUSIP.931142103' and wmt['directory_status'] == 'unique_R'
    wd = wmt['directory']
    wmt['trading_history'] = histories
    wmt['last_H_before_each_Q'] = []
    for q in wmt.get('closing_crosses', []):
        prior = [h for h in histories if h['locate'] == wd['locate'] and h['seq'] < q['seq'] and h['time_ns_et'] < q['time_ns_et']]
        wmt['last_H_before_each_Q'].append(max(prior, key=lambda h: h['seq']) if prior else None)
    primary = [x for x in out if x['directory_status'] == 'unique_R' and x['directory']['category'] == 'Q' and x['directory']['authenticity'] == 'P']
    counts = {'issues': len(out), 'directory_status': dict(Counter(x['directory_status'] for x in out)), 'category_and_authenticity': dict(Counter(x['directory']['category'] + '/' + x['directory']['authenticity'] for x in out if x['directory_status'] == 'unique_R')), 'all_cross_status': dict(Counter(x['cross_status'] for x in out)), 'nasdaq_primary_denominator': len(primary), 'nasdaq_primary_cross_status': dict(Counter(x['cross_status'] for x in primary))}
    primary_q = [q for x in primary for q in x.get('closing_crosses', [])]
    counts['nasdaq_primary_Q_records'] = {'total': len(primary_q), 'zero_price': sum(q['price_raw_1e4_usd'] == 0 for q in primary_q), 'zero_shares': sum(q['shares'] == 0 for q in primary_q), 'broken': sum(q['broken'] for q in primary_q)}
    counts['nasdaq_primary_issues_with_zero_Q'] = [x['ticker'] for x in primary if any(q['price_raw_1e4_usd'] == 0 or q['shares'] == 0 for q in x.get('closing_crosses', []))]
    witnesses = {name: directories[name] for name in ('BRK/B', 'BRK.B', 'BRK B', 'BF/B', 'BF.B', 'BF B')}
    return {'stream': meta, 'counts': counts, 'wmt': wmt, 'symbol_witnesses': witnesses, 'issues': out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('archive', type=Path)
    ap.add_argument('--sha256', required=True, help='SHA-256 из полной квитанции загрузки')
    ap.add_argument('--out', type=Path, default=HERE/'result.json')
    args = ap.parse_args()
    assert re.fullmatch('[0-9a-f]{64}', args.sha256)
    assert args.archive.stat().st_size == SIZE
    sha = digest(args.archive)
    assert sha == args.sha256, 'SHA-256 отличается от квитанции'
    source = ROOT/'research/data_foundation/s02/admissions.parquet'
    source_hash = digest(source)
    assert source_hash == 'a131cef774e4ef629487019f2d4a063b44c571ae3a6ec223eed759a965682ffa'
    issues = roster(source)
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/'extract'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(HERE/'extract.c'), '-lz', '-o', str(exe)], check=True)
        with tempfile.TemporaryFile(mode='w+t') as data:
            subprocess.run([str(exe), str(args.archive)], stdout=data, check=True)
            data.seek(0)
            result = summarize(data, issues)
    with args.archive.open('rb') as f:
        f.seek(-8, 2)
        trailer = f.read(8)
    crc = int.from_bytes(trailer[:4], 'little')
    isize = int.from_bytes(trailer[4:], 'little')
    assert result['stream']['uncompressed_bytes'] % (1 << 32) == isize
    result['source'] = {'url': URL, 'archive_bytes': SIZE, 'etag': '1e0561ed24dd1:0', 'sha256': sha, 'gzip_trailer_crc32_hex': f'{crc:08x}', 'gzip_trailer_isize': isize, 'gzip_crc_and_eof': 'verified_by_zlib_read_and_close', 'itch_system_final_C': True, 'admissions_sha256': source_hash, 'signal_date': '2025-11-28', 'session_date': '2025-12-09'}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({'source': result['source'], 'stream': result['stream'], 'counts': result['counts'], 'wmt': result['wmt']}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
