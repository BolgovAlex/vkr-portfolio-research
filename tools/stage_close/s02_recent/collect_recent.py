"""Freeze or restore original published Shelton N-PORT ticker evidence."""

from datetime import datetime
from pathlib import Path
import hashlib
import json
import os
import time
from urllib.parse import urljoin

from lxml import html
import requests


ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/stage_close/s02_recent'
RAW = OUT / 'raw'
SOURCE_MANIFEST = OUT / 'source_manifest.json'
SEC = 'https://www.sec.gov'
AGENT = os.environ.get('VKR_SEC_USER_AGENT', 'VKR Research public-data review research@example.org')


def json_file(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def sha256(path):
    with path.open('rb') as stream:
        checksum = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def freeze(url, filename, expected=None):
    path = RAW / filename
    if not path.exists():
        for attempt in range(3):
            try:
                reply = requests.get(url, headers={'User-Agent': AGENT}, timeout=25)
                reply.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        checksum = hashlib.sha256(reply.content).hexdigest()
        if expected is not None and checksum != expected:
            raise ValueError(f'Changed SEC document: {url}')
        path.write_bytes(reply.content)
    checksum = sha256(path)
    if expected is not None and checksum != expected:
        raise ValueError(f'Changed local document: {path}')
    return {'file': path.relative_to(ROOT).as_posix(), 'url': url,
            'bytes': path.stat().st_size, 'sha256': checksum}


def index_metadata(index, accession, series):
    root = html.fromstring((ROOT / index['file']).read_bytes())
    if not root.xpath(f'//table//td[normalize-space()="{series}"]') and series not in root.text_content():
        raise ValueError(f'{accession} is missing the expected SEC series {series}')
    values = {key.text_content().strip(): key.getnext().text_content().strip()
              for key in root.xpath('//div[@class="infoHead"]')}
    accepted = datetime.fromisoformat(values['Accepted'])
    file_links = root.xpath('//table//a[normalize-space()="primary_doc.xml"]/@href')
    if len(file_links) != 1 or not file_links[0].endswith(f'/{accession.replace("-", "")}/primary_doc.xml'):
        raise ValueError(f'Unexpected N-PORT source path in {accession}')
    return {'accession': accession, 'report_date': values['Period of Report'],
            'filing_date': values['Filing Date'], 'accepted_at_et': accepted.isoformat(),
            'document_url': urljoin(SEC, file_links[0])}


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    if SOURCE_MANIFEST.exists():
        manifest = json.loads(SOURCE_MANIFEST.read_bytes())
        for report in manifest['reports']:
            for artifact in [report['index'], report['xml']]:
                freeze(artifact['url'], Path(artifact['file']).name, artifact['sha256'])
        print(f'Verified {2 * len(manifest["reports"])} frozen SEC documents')
        return
    protocol = json.loads((OUT / 'protocol.json').read_bytes())
    reports = []
    for accession in protocol['filing_accessions']:
        folder = f'{SEC}/Archives/edgar/data/{int(protocol["shelton_cik"])}/{accession.replace("-", "")}'
        index = freeze(f'{folder}/{accession}-index.htm', f'{accession}-index.htm')
        record = index_metadata(index, accession, protocol['shelton_series'])
        record['xml'] = freeze(record.pop('document_url'), f'{accession}-primary_doc.xml')
        record['index'] = index
        reports.append(record)
    json_file(SOURCE_MANIFEST, {'cik': protocol['shelton_cik'], 'series_id': protocol['shelton_series'],
                                'registrant': 'SHELTON FUNDS', 'series': 'S&P 500 Index Fund',
                                'reports': reports})
    print(f'Collected {len(reports)} original SEC filings with original EDGAR index pages')


if __name__ == '__main__':
    main()
