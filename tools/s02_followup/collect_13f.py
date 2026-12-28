"""Freeze early Mutual of America filings and record any failed retrievals."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s02/followup'
RAW = OUT / 'raw'
CIK = '0000922127'
AGENT = os.environ.get('VKR_SEC_USER_AGENT', 'VKR Research public-data review research@example.org')


def json_file(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def fetch(url, path):
    if not path.exists():
        for attempt in range(2):
            try:
                reply = requests.get(url, headers={'User-Agent': AGENT}, timeout=10)
                if reply.status_code == 404:
                    return {'url': url, 'http_status': 404}
                reply.raise_for_status()
                path.write_bytes(reply.content)
                break
            except requests.RequestException as error:
                if attempt == 1:
                    return {'url': url, 'error': str(error)}
                time.sleep(1)
    raw = path.read_bytes()
    return {'url': url, 'file': path.relative_to(ROOT).as_posix(), 'sha256': sha256(raw).hexdigest(), 'bytes': len(raw)}


def collect(filing):
    accession = filing['accessionNumber']
    base = f'https://www.sec.gov/Archives/edgar/data/{int(CIK)}/{accession.replace("-", "")}'
    docs = tuple(dict.fromkeys((filing['primaryDocument'] or f'{accession}.txt', f'{accession}.txt')))
    attempts = []
    for doc in docs:
        result = fetch(f'{base}/{doc}', RAW / f'{accession}-{doc}')
        if 'sha256' in result:
            break
        attempts.append(result)
    return {'accession': accession, 'form': filing['form'], 'report_date': filing['reportDate'],
            'filing_date': filing['filingDate'], 'accepted_at_utc': filing['acceptanceDateTime'],
            'index_url': f'{base}/{accession}-index.htm', **result, 'failed_attempts': attempts}


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = OUT / 'source_manifest.json'
    if manifest.exists():
        raise FileExistsError(f'Sources already frozen in {manifest}')
    submissions = fetch(f'https://data.sec.gov/submissions/CIK{CIK}.json', RAW / f'CIK{CIK}.json')
    contents = json.loads((ROOT / submissions['file']).read_bytes())
    assert not contents['filings']['files']
    recent = contents['filings']['recent']
    rows = (dict(zip(recent, values)) for values in zip(*recent.values()))
    filings = [row for row in rows if row['form'] == '13F-HR' and '1999-01-01' <= row['reportDate'] <= '2004-09-30']
    with ThreadPoolExecutor(3) as executor:
        objects = list(executor.map(collect, sorted(filings, key=lambda row: row['reportDate'])))
    json_file(manifest, {'cik': CIK, 'registrant': contents['name'], 'submissions': submissions, 'filings': objects})
    print(f'{sum("file" in row for row in objects)} of {len(objects)} filings saved')


if __name__ == '__main__':
    main()
