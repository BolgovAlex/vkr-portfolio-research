"""Однократно сохранить открытые документы и ответы архивных индексов A19."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PRIVATE = Path(__file__).resolve().parents[4] / 'private'
URLS = {
    'expd_8k_20200520.pdf': 'https://investor.expeditors.com/~/media/Files/E/Expeditors-IR-V2/8k-files/EXPD%20QA%208K%20filed%2052020.pdf',
    'usaa_20190930.pdf': 'https://content.usaa.com/mcontent/static_assets/MMF/MONHLD_FND0034.pdf',
    'wayback_cdx_20201127.json': 'https://web.archive.org/cdx/search/cdx?url=www.nasdaqtrader.com%2Ffiles%2Fcrosses%2FCrossStats20201127.txt&output=json&fl=timestamp%2Coriginal%2Cstatuscode%2Cdigest%2Clength',
    'wayback_availability_20201127.json': 'https://archive.org/wayback/available?url=www.nasdaqtrader.com%2Ffiles%2Fcrosses%2FCrossStats20201127.txt&timestamp=20201128',
    'arquivo_20201127.json': 'https://arquivo.pt/textsearch?versionHistory=www.nasdaqtrader.com%2Ffiles%2Fcrosses%2FCrossStats20201127.txt&maxItems=10',
    'sec_2019_npx.txt': 'https://www.sec.gov/Archives/edgar/data/763852/000143893419000365/BRDG4F_0000763852_2019.txt',
}


def now():
    return datetime.now(timezone.utc).isoformat()


def fetch(item):
    name, url = item
    result = {'name': name, 'url': url, 'started_at_utc': now()}
    request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Encoding': 'identity'})
    try:
        response = urlopen(request, timeout=35)
    except HTTPError as exc:
        response = exc
    except Exception as exc:
        result.update(failed_at_utc=now(), error=type(exc).__name__ + ': ' + str(exc))
        return result
    with response:
        data = response.read()
        received = now()
        result.update(status=response.status, final_url=response.url,
                      headers=list(response.headers.items()), received_at_utc=received,
                      bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    (PRIVATE / 'source_checks' / name).write_bytes(data)
    return result


def main():
    target = PRIVATE / 'source_checks/receipts.json'
    if target.exists():
        raise FileExistsError('снимок уже получен, повтор запроса не запускается')
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(fetch, URLS.items()))
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    for r in records:
        print(r['name'], r.get('status', r.get('error')), r.get('sha256', ''))


if __name__ == '__main__':
    main()
