"""Однократно сохранить выбранные полные подачи SEC без вывода текста."""

import csv
import hashlib
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
PRIVATE = Path('/Users/asbolgov/Documents/ChatGPT/вкр/R16_TERRA_A_draft/private/filings')
SELECTION_SHA = '9531149d8ac8ab18a135139bed9d049122d0a397150754e7a5a2fc2601838d9a'
MAX_BYTES = 40 * 1024 * 1024
lock = threading.Lock()
last_start = 0.0


def now():
    return datetime.now(timezone.utc).isoformat()


def fetch(row):
    global last_start
    name = row['filename'].rsplit('/', 1)[-1]
    url = 'https://www.sec.gov/Archives/' + row['filename']
    record = {'symbol_hint': row['symbol_hint'], 'cik': row['cik'], 'form': row['form'],
              'filed_date': row['filed_date'], 'filename': row['filename'], 'url': url}
    with lock:
        delay = 0.4 - (time.monotonic() - last_start)
        if delay > 0:
            time.sleep(delay)
        record['started_at_utc'] = now()
        last_start = time.monotonic()
    request = Request(url, headers={'User-Agent': 'Academic research info researcher@example.org',
                                    'Accept-Encoding': 'identity'})
    try:
        with urlopen(request, timeout=40) as response:
            data = response.read(MAX_BYTES + 1)
            record.update(status=response.status, final_url=response.url, received_at_utc=now())
        if len(data) > MAX_BYTES:
            record.update(error='body_exceeds_budget', partial_bytes=len(data),
                          partial_sha256=hashlib.sha256(data).hexdigest())
        else:
            (PRIVATE / name).write_bytes(data)
            record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    except HTTPError as exc:
        record.update(status=exc.code, failed_at_utc=now(), error='HTTPError')
    except Exception as exc:
        record.update(failed_at_utc=now(), error=type(exc).__name__)
    return record


def main():
    selection = (HERE / 'filing_selection.csv').read_bytes()
    if hashlib.sha256(selection).hexdigest() != SELECTION_SHA:
        raise ValueError('не совпал SHA-256 выбранных отчетов')
    rows = list(csv.DictReader(io.StringIO(selection.decode('utf-8'), newline='')))
    if len(rows) != 65 or len({r['filename'] for r in rows}) != 65:
        raise ValueError('неверный список отчетов')
    PRIVATE.mkdir(parents=True, exist_ok=True)
    target = PRIVATE / 'receipts.json'
    if target.exists() or any(PRIVATE.iterdir()):
        raise FileExistsError('снимок уже начат, повтор без отдельной проверки запрещен')
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(fetch, rows))
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    failures = [r for r in records if r.get('status') != 200 or 'sha256' not in r]
    print('отчетов:', len(records), 'сохранено:', len(records) - len(failures), 'пробелов:', len(failures))
    for r in failures:
        print('пробел:', r['symbol_hint'], r['filed_date'], r.get('status', ''), r.get('error', ''))


if __name__ == '__main__':
    main()
