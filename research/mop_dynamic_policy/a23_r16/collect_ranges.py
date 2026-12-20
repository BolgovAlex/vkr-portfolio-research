"""Один ограниченный Range-запрос для пяти крупных подач SEC."""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
PRIVATE = Path('/Users/asbolgov/Documents/ChatGPT/вкр/R16_TERRA_A_draft/private/filings')
PINS_SHA = 'e33b520649dced3b0eebeba42fde1825550051264befdcf1746fd2f6f11d1ddb'
MAX_BYTES = 2 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat()


def main():
    raw = (HERE / 'filing_pins.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != PINS_SHA:
        raise ValueError('не совпал манифест попыток')
    pending = [r for r in json.loads(raw)['filings'] if r.get('error') == 'body_exceeds_budget']
    if len(pending) != 5:
        raise ValueError('не совпал список крупных файлов')
    target = PRIVATE / 'range_receipts.json'
    if target.exists():
        raise FileExistsError('Range уже запрошен, повтор запрещен')
    records = []
    for r in pending:
        record = {k: r[k] for k in ('symbol_hint', 'cik', 'form', 'filed_date', 'filename', 'url')}
        record['started_at_utc'] = now()
        request = Request(r['url'], headers={'User-Agent': 'Academic research info researcher@example.org',
                                             'Accept-Encoding': 'identity', 'Range': f'bytes=0-{MAX_BYTES - 1}'})
        try:
            with urlopen(request, timeout=40) as response:
                record.update(status=response.status, final_url=response.url,
                              content_range=response.headers.get('Content-Range', ''),
                              etag=response.headers.get('ETag', ''), last_modified=response.headers.get('Last-Modified', ''),
                              received_at_utc=now())
                if response.status != 206:
                    record['error'] = 'range_not_honored'
                    records.append(record)
                    continue
                data = response.read(MAX_BYTES + 1)
            match = re.fullmatch(r'bytes 0-([0-9]+)/([0-9]+)', record['content_range'])
            if not match or len(data) != int(match.group(1)) + 1 or len(data) > MAX_BYTES:
                record['error'] = 'invalid_content_range'
            else:
                name = r['filename'].rsplit('/', 1)[-1] + '.range'
                (PRIVATE / name).write_bytes(data)
                record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                              total_bytes=int(match.group(2)), scope='partial_first_bytes')
        except HTTPError as exc:
            record.update(status=exc.code, failed_at_utc=now(), error='HTTPError')
        except Exception as exc:
            record.update(failed_at_utc=now(), error=type(exc).__name__)
        records.append(record)
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    for r in records:
        print(r['symbol_hint'], r['filed_date'], 'HTTP', r.get('status', ''), r.get('error', r.get('scope', '')))


if __name__ == '__main__':
    main()
