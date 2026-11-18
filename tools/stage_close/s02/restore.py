"""Restore the frozen accession documents used in the build from public EDGAR URLs."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import time

import requests

from collect import AGENT, RAW, ROOT, digest
from build import load_json


def restore(record):
    path = ROOT / record['file']
    if not path.exists():
        for attempt in range(3):
            try:
                response = requests.get(record['url'], headers={'User-Agent': AGENT}, timeout=55)
                response.raise_for_status()
                content = response.content
                break
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        if hashlib.sha256(content).hexdigest() != record['sha256']:
            raise ValueError(f'EDGAR document differs from the frozen version: {record["url"]}')
        path.write_bytes(content)
    if digest(path) != record['sha256']:
        raise ValueError(f'Unexpected source version; restore the original file: {path}')


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    structured = load_json('source_manifest.json')
    legacy = load_json('historical_source_manifest.json')
    unique = {doc['file']: doc for doc in [*structured['nport'], *legacy['old_spy'], *legacy['vanguard_500_proxy']]}
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(restore, unique.values()))
    print(f'Verified {len(unique)} frozen EDGAR accession documents')


if __name__ == '__main__':
    main()
