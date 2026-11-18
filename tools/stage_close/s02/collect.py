"""Freeze public SPY EDGAR reports and source metadata for the S02 audit."""

import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/stage_close/s02'
RAW = OUT / 'raw'
MASTER = 'https://data.sec.gov/submissions/CIK0000884394.json'
FUND = 'https://www.sec.gov/Archives/edgar/data/884394'
AGENT = os.environ.get('VKR_SEC_USER_AGENT', 'VKR Research public-data review research@example.org')


def json_file(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(url, name):
    path = RAW / name
    if not path.exists():
        for attempt in range(3):
            try:
                reply = requests.get(url, headers={'User-Agent': AGENT}, timeout=35)
                reply.raise_for_status()
                path.write_bytes(reply.content)
                break
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
    return {'file': str(path.relative_to(ROOT).as_posix()), 'url': url,
            'sha256': digest(path), 'bytes': path.stat().st_size}


def get_filing(row):
    accession = row['accessionNumber']
    url = f'{FUND}/{accession.replace("-", "")}'
    doc = Path(row['primaryDocument']).name or f'{accession}.txt'
    return {'accession': accession, 'form': row['form'], 'report_date': row['reportDate'],
            'filing_date': row['filingDate'], 'accepted_at_utc': row['acceptanceDateTime'],
            'edgar_record': f'{url}/{accession}-index.htm',
            **fetch(f'{url}/{doc}', f'{accession}-{doc}')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='verify frozen file hashes without network')
    args = parser.parse_args()
    manifest = OUT / 'source_manifest.json'
    if args.check or manifest.exists():
        record = json.loads(manifest.read_text(encoding='utf-8'))
        for item in [record['submissions'], *record['nport'], *record['older_probes']]:
            if digest(ROOT / item['file']) != item['sha256']:
                raise ValueError(f'Unexpected source version: {item["file"]}')
        print(f'Checked {1 + len(record["nport"]) + len(record["older_probes"])} SEC objects')
        return

    RAW.mkdir(parents=True, exist_ok=True)
    master = fetch(MASTER, 'CIK0000884394.json')
    filings = json.loads((ROOT / master['file']).read_text(encoding='utf-8'))['filings']
    assert not filings['files'], 'Add archived submissions to the chronology before continuing'
    recent = pd.DataFrame(filings['recent'])
    reports = recent.loc[recent.form.isin(['NPORT-P', 'NPORT-P/A']) & recent.filingDate.le('2025-12-31')]
    reports = reports.sort_values(['filingDate', 'acceptanceDateTime', 'accessionNumber'])
    old_accessions = ['0000950135-99-005434', '0000950135-00-005227',
                      '0000950135-08-007648', '0001193125-18-334730']
    older = recent.loc[recent.accessionNumber.isin(old_accessions)].sort_values('filingDate')
    assert len(older) == len(old_accessions)
    with ThreadPoolExecutor(max_workers=3) as executor:
        nport = list(executor.map(get_filing, reports.to_dict('records')))
        probes = list(executor.map(get_filing, older.to_dict('records')))
    json_file(manifest, {'registrant': 'SPDR S&P 500 ETF Trust', 'cik': '0000884394',
                         'freeze_filing_date': '2025-12-31', 'submissions': master,
                         'nport': nport, 'older_probes': probes})
    print(f'Collected {len(nport)} public NPORT records and {len(probes)} older probes')


if __name__ == '__main__':
    main()
