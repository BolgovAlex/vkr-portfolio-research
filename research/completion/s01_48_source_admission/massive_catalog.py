"""Check file metadata for all fixed S01 boundary dates without reading ticks."""

from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen


OUT = Path(__file__).resolve().parent
CATALOG = 'https://massive.com/docs/flat-files/stocks/trades'
BUCKET = 'https://files.massive.com/flatfiles'
PREFIX = 'us_stocks_sip/trades_v1'


def catalog_entry(day):
    month = day[:7].replace('-', '/')
    page = f'{CATALOG}/{month}'
    path = f'{PREFIX}/{month}/{day}.csv.gz'
    request = Request(page, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'text/html'})
    with urlopen(request, timeout=25) as response:
        html = response.read().decode('utf-8')
    pattern = r'\\"path\\":\\"' + re.escape(path) + r'\\",\\"size\\":(\d+)'
    sizes = set(re.findall(pattern, html))
    assert len(sizes) == 1, (page, day, sorted(sizes))
    return {'session': day, 'catalog': page, 'path': path, 'size_bytes': int(sizes.pop())}


def public_access(entry):
    url = f"{BUCKET}/{entry['path']}"
    try:
        with urlopen(Request(url, headers={'Range': 'bytes=0-127'}), timeout=15) as response:
            return {'url': url, 'http_status': response.status}
    except HTTPError as error:
        with error:
            body = error.read()
        return {'url': url, 'http_status': error.code, 'body_bytes': len(body),
                'body_sha256': sha256(body).hexdigest()}


def main():
    source = OUT.parent / 's01_boundary_evidence_gap/by_boundary.csv'
    with source.open(encoding='utf-8', newline='') as stream:
        sessions = [row['session'] for row in DictReader(stream)]
    assert len(sessions) == 49 and sessions == sorted(set(sessions))
    with ThreadPoolExecutor(max_workers=4) as pool:
        inventory = list(pool.map(catalog_entry, sessions))
    pilot = [entry for entry in inventory if entry['session'] in ('2023-10-02', '2023-11-01')]
    assert len(pilot) == 2
    report = {'checked_at_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
              'calendar_sha256': sha256(source.read_bytes()).hexdigest(),
              'total_catalog_bytes': sum(entry['size_bytes'] for entry in inventory),
              'pilot_anonymous_range_get': [public_access(entry) for entry in pilot],
              'files': inventory}
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
