"""Freeze older SPY schedules and dated Vanguard 500 Index Fund ticker observations."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import pandas as pd

from collect import OUT, RAW, ROOT, digest, fetch, get_filing, json_file


VANGUARD = 'https://www.sec.gov/Archives/edgar/data/36405'


def get_proxy(row):
    accession = row['accessionNumber']
    url = f'{VANGUARD}/{accession.replace("-", "")}'
    doc = Path(row['primaryDocument']).name
    return {'accession': accession, 'form': row['form'], 'report_date': row['reportDate'],
            'filing_date': row['filingDate'], 'accepted_at_utc': row['acceptanceDateTime'],
            'edgar_record': f'{url}/{accession}-index.htm',
            **fetch(f'{url}/{doc}', f'{accession}-{doc}')}


def main():
    manifest = OUT / 'historical_source_manifest.json'
    source = json.loads((OUT / 'source_manifest.json').read_text(encoding='utf-8'))
    if manifest.exists():
        record = json.loads(manifest.read_text(encoding='utf-8'))
        for item in sum(record.values(), []):
            if digest(ROOT / item['file']) != item['sha256']:
                raise ValueError(f'Unexpected source version: {item["file"]}')
        print(f'Checked {sum(len(v) for v in record.values())} historical SEC objects')
        return

    spy = pd.DataFrame(json.loads((ROOT / source['submissions']['file']).read_bytes())['filings']['recent'])
    old = spy.loc[spy.form.isin(['N-30D', 'N-30D/A', 'NPORT-EX', 'N-CSR']) &
                  spy.filingDate.ge('1999-01-01') & spy.filingDate.lt('2019-11-18')]
    old = old.sort_values(['filingDate', 'acceptanceDateTime'])
    RAW.mkdir(parents=True, exist_ok=True)
    v_idx = [fetch(f'https://data.sec.gov/submissions/{name}', name) for name in
             ('CIK0000036405.json', 'CIK0000036405-submissions-001.json')]
    v_current = json.loads((ROOT / v_idx[0]['file']).read_bytes())
    v_prior = json.loads((ROOT / v_idx[1]['file']).read_bytes())
    dates = pd.concat([pd.DataFrame(v_current['filings']['recent']), pd.DataFrame(v_prior)])
    proxies = dates.loc[dates.form.eq('N-PX') & dates.filingDate.lt('2024-01-01') & (
        dates.primaryDocument.str.contains(r'(?:index(?:funds|500fund)?0*40\.htm|(?:d|-)1_npx\.txt)$', regex=True)
    )].sort_values('filingDate')
    assert list(proxies.filingDate.str[:4]) == [str(year) for year in range(2004, 2024)]
    with ThreadPoolExecutor(max_workers=3) as executor:
        old_files = list(executor.map(get_filing, old.to_dict('records')))
        proxy_files = list(executor.map(get_proxy, proxies.to_dict('records')))
    json_file(manifest, {'vanguard_submissions': v_idx, 'old_spy': old_files, 'vanguard_500_proxy': proxy_files})
    print(f'Collected {len(old_files)} older SPY schedules and {len(proxy_files)} Vanguard 500 proxies')


if __name__ == '__main__':
    main()
