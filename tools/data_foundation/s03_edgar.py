"""Collect the original EDGAR indexes and annual reports for the S03 recovery."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Lock
import time

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/data_foundation/s03'
RAW = OUT / 'local/sec'
SEC = 'https://www.sec.gov/Archives/'
USER_AGENT = os.environ.get('VKR_SEC_USER_AGENT', 'VKR Research public-data review research@example.org')
LIMIT = Lock()
LAST_START = 0.0
FORMS = {'10-K', '10-K/A', '10-K405', '10-K405/A'}


def digest(data):
    return sha256(data).hexdigest()


def saved_report_path(path):
    compact = path.with_suffix('.txt.gz')
    return compact if compact.is_file() else path


def read_report(path):
    saved = saved_report_path(path)
    return gzip.decompress(saved.read_bytes()) if saved.suffix == '.gz' else saved.read_bytes()


def compact_report(path):
    receipt = json.loads(path.with_suffix('.txt.json').read_bytes())
    body = path.read_bytes()
    assert receipt['sha256'] == digest(body), path
    compact = path.with_suffix('.txt.gz')
    if not compact.is_file():
        staged = compact.with_suffix('.tmp')
        staged.write_bytes(gzip.compress(body, compresslevel=1, mtime=0))
        assert digest(gzip.decompress(staged.read_bytes())) == receipt['sha256'], path
        staged.replace(compact)
    assert digest(gzip.decompress(compact.read_bytes())) == receipt['sha256'], path
    # The compact cache contains the identical report bytes and original receipt.
    path.unlink()


def collect_one(item):
    global LAST_START
    url, path = item
    receipt_path = path.with_suffix(path.suffix + '.json')
    is_report = path.suffix == '.txt'
    cached = saved_report_path(path) if is_report else path
    if cached.is_file() and receipt_path.is_file():
        receipt = json.loads(receipt_path.read_bytes())
        contents = read_report(path) if is_report else cached.read_bytes()
        if receipt['url'] != url or receipt['sha256'] != digest(contents):
            raise ValueError(f'Changed source {path}')
        return receipt
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with LIMIT:
            time.sleep(max(0.0, LAST_START + 0.24 - time.monotonic()))
            LAST_START = time.monotonic()
        response = requests.get(url, headers={'User-Agent': USER_AGENT}, timeout=(10, 40))
        receipt = {'url': url, 'path': path.relative_to(OUT).as_posix(), 'http_status': response.status_code,
                   'sha256': None, 'bytes': len(response.content)}
        if response.status_code == 200:
            valid = response.content.startswith(b'\x1f\x8b') if path.suffix == '.gz' else (
                b'<SEC-HEADER>' in response.content[:10000] or b'<IMS-HEADER>' in response.content[:10000])
            if valid:
                receipt['sha256'] = digest(response.content)
                if is_report:
                    path.with_suffix('.txt.gz').write_bytes(gzip.compress(response.content, compresslevel=1, mtime=0))
                else:
                    path.write_bytes(response.content)
    except requests.RequestException as error:
        receipt = {'url': url, 'path': path.relative_to(OUT).as_posix(), 'http_status': None,
                   'sha256': None, 'error': type(error).__name__}
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=True) + '\n', encoding='utf-8')
    return receipt


def collect(items):
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, receipt in enumerate(pool.map(collect_one, items), 1):
            if i == 1 or i % 100 == 0:
                print(i, receipt['http_status'], receipt['url'], flush=True)


def index_items(years):
    return [(f'{SEC}edgar/full-index/{year}/QTR{quarter}/master.gz',
             RAW / 'indexes' / f'{year}q{quarter}.gz')
            for year in years for quarter in (1, 2, 3, 4)]


def read_indexes(first_year=1998, last_year=2011):
    records = []
    for url, path in index_items(range(first_year, last_year + 1)):
        receipt = json.loads(path.with_suffix('.gz.json').read_bytes())
        compressed = path.read_bytes()
        assert receipt['url'] == url and digest(compressed) == receipt['sha256']
        for line in gzip.decompress(compressed).decode('latin-1').splitlines():
            parts = line.split('|')
            if len(parts) != 5 or parts[2] not in FORMS:
                continue
            cik, name, form, filed, archive = parts
            records.append((cik.zfill(10), name, form, filed, archive, receipt['sha256']))
    return pd.DataFrame(records, columns=['cik', 'edgar_name', 'form', 'filed', 'archive', 'index_sha256'])


def report_items(archives):
    return [(SEC + value, RAW / 'filings' / value.rsplit('/', 2)[-2] / value.rsplit('/', 1)[-1])
            for value in archives]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=['indexes', 'reports', 'replay', 'compact'])
    cli.add_argument('--first-year', type=int, default=1998)
    cli.add_argument('--last-year', type=int, default=2011)
    cli.add_argument('--max-reports', type=int)
    cli.add_argument('--only-unseen', action='store_true')
    cli.add_argument('--retry-failed', action='store_true')
    args = cli.parse_args()
    if args.mode == 'indexes':
        collect(index_items(range(args.first_year, args.last_year + 1)))
    elif args.mode == 'reports':
        candidates = pd.read_parquet(OUT / 'local/annual_report_candidates.parquet')
        items = report_items(candidates.archive.drop_duplicates())
        if args.only_unseen:
            items = [(url, path) for url, path in items if not path.with_suffix(path.suffix + '.json').is_file()]
        if args.retry_failed:
            items = [(url, path) for url, path in items if not saved_report_path(path).is_file()]
            attempts = OUT / 'local/report_attempt_history.jsonl'
            with attempts.open('a', encoding='utf-8') as stream:
                for _, path in items:
                    receipt = path.with_suffix(path.suffix + '.json')
                    if receipt.is_file():
                        stream.write(json.dumps(json.loads(receipt.read_bytes())) + '\n')
        collect(items[:args.max_reports])
    elif args.mode == 'replay':
        manifest = json.loads((OUT / 'sources.json').read_bytes())
        expected = [receipt for key in ('indexes', 'original_reports') for receipt in manifest[key] if receipt['sha256']]
        collect([(receipt['url'], OUT / receipt['path']) for receipt in expected])
        for receipt in expected:
            path = OUT / receipt['path']
            data = read_report(path) if path.suffix == '.txt' else path.read_bytes()
            assert digest(data) == receipt['sha256'], receipt['path']
    else:
        expected_root = (OUT / 'local/sec/filings').resolve()
        existing = sorted(path for path in expected_root.glob('*/*.txt') if path.with_suffix('.txt.json').is_file())
        assert expected_root == (RAW / 'filings').resolve()
        assert all(path.resolve().is_relative_to(expected_root) for path in existing)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for _ in pool.map(compact_report, existing):
                pass


if __name__ == '__main__':
    main()
