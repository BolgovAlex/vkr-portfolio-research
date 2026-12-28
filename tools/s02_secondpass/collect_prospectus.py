"""Collect SEC First Trust Forms 487 for the early-coverage experiment."""

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s02/secondpass'
LOCAL = ROOT / '.research_work/long_history/s02_secondpass'
RAW = LOCAL / 'raw'
sys.path.append(str(ROOT / 'tools/s02_followup'))
from collect_13f import AGENT, json_file


ARCHIVES = 'https://www.sec.gov/Archives/'
QUARTERS = [(1998, 4), *((year, qtr) for year in (1999, 2000, 2001) for qtr in range(1, 5)), (2002, 1), (2002, 2)]
CUTOFF = '2002-04-30'


def receipt(url, path):
    raw = path.read_bytes()
    return {'url': url, 'file': path.relative_to(ROOT).as_posix(), 'bytes': len(raw),
            'sha256': sha256(raw).hexdigest()}


def download(url, path):
    if path.exists():
        return receipt(url, path)
    for attempt in range(3):
        try:
            response = requests.get(url, headers={'User-Agent': AGENT}, timeout=10)
            time.sleep(0.6)
            if response.ok and len(response.content) > 500:
                path.write_bytes(response.content)
                return receipt(url, path)
            error = f'HTTP {response.status_code}'
            if response.status_code == 404:
                break
        except requests.RequestException as exc:
            error = str(exc)
    return {'url': url, 'error': error}


def scan_master(year, quarter):
    name = f'{year}_QTR{quarter}_master.idx'
    source = download(f'{ARCHIVES}edgar/full-index/{year}/QTR{quarter}/master.idx', RAW / name)
    raw = (ROOT / source['file']).read_text(encoding='latin1')
    selected = []
    for line in raw.splitlines():
        parts = line.split('|')
        if len(parts) != 5:
            continue
        cik, company, form, filed, archive_path = parts
        # First Trust's filing agent accession prefix plus its FT-series registrant name.
        first_trust = '0000875626-' in archive_path and re.fullmatch(r'FT\s*[0-9]+', company)
        supplementary = archive_path.endswith(('0000950131-00-006458.txt', '0000912057-00-046836.txt'))
        if form == '487' and filed <= CUTOFF and (first_trust or supplementary):
            selected.append({'cik': cik, 'registrant': company, 'filing_date': filed,
                             'archive_path': archive_path, 'form': form})
    return source, selected


def get_filing(record):
    accession = Path(record['archive_path']).stem
    return {**record, 'accession': accession,
            **download(ARCHIVES + record['archive_path'], RAW / f'{accession}.txt')}


def restore(record):
    path = ROOT / record['file']
    result = download(record['url'], path)
    if result.get('sha256') != record['sha256']:
        raise ValueError(f'SEC source differs from the pinned capture: {record["url"]}')
    return result


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    manifest_path = OUT / 'source_manifest.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_bytes())
        pinned = manifest['indices'] + [row for row in manifest['filings'] if 'file' in row]
        with ThreadPoolExecutor(4) as executor:
            restored = list(executor.map(restore, pinned))
        print(f'{len(restored)} pinned original SEC files available')
        return
    with ThreadPoolExecutor(4) as executor:
        masters = list(executor.map(lambda pair: scan_master(*pair), QUARTERS))
        records = {row['archive_path']: row for _, candidates in masters for row in candidates}
        filings = list(executor.map(get_filing, sorted(records.values(), key=lambda row: row['filing_date'])))
    json_file(manifest_path, {'indices': [item for item, _ in masters], 'filings': filings})
    print(f'{len(masters)} quarterly indexes; {sum("file" in row for row in filings)} of {len(filings)} filings saved')


if __name__ == '__main__':
    main()
