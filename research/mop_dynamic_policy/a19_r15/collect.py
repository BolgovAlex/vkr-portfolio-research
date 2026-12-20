"""Однократно сохранить официальные CrossStats для lag-сессий очереди A19."""

import csv
import ftplib
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

PRIVATE = Path(__file__).resolve().parents[4] / 'private'
QUEUE_SHA256 = 'c15720814cbd9af5d7abd93d733c65966fb5f611a13fbda18731ad972309241b'


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def get_day(day):
    filename = 'CrossStats' + day.replace('-', '') + '.txt'
    ftp_url = 'ftp://ftp.nasdaqtrader.com/Files/crosses/' + filename
    https_url = 'https://www.nasdaqtrader.com/files/crosses/' + filename
    result = {'day': day, 'filename': filename, 'ftp_url': ftp_url, 'https_url': https_url}
    ftp_start = now()
    try:
        raw = io.BytesIO()
        with ftplib.FTP('ftp.nasdaqtrader.com', timeout=35) as ftp:
            ftp.login()
            ftp.cwd('/Files/crosses')
            before = ftp.sendcmd('MDTM ' + filename)
            transfer = ftp.retrbinary('RETR ' + filename, raw.write)
            after = ftp.sendcmd('MDTM ' + filename)
        received = now()
        data = raw.getvalue()
        (PRIVATE / 'crossstats_ftp' / filename).write_bytes(data)
        result['ftp'] = {'started_at_utc': ftp_start, 'received_at_utc': received,
                         'mdtm_before': before, 'mdtm_after': after, 'response': transfer,
                         'bytes': len(data), 'sha256': sha(data)}
    except Exception as exc:
        result['ftp'] = {'started_at_utc': ftp_start, 'failed_at_utc': now(),
                         'error': type(exc).__name__ + ': ' + str(exc)}
    http_start = now()
    try:
        request = Request(https_url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Encoding': 'identity'})
        with urlopen(request, timeout=35) as response:
            data = response.read()
            received = now()
            info = {'started_at_utc': http_start, 'received_at_utc': received,
                    'status': response.status, 'final_url': response.url,
                    'headers': list(response.headers.items()), 'bytes': len(data), 'sha256': sha(data)}
        (PRIVATE / 'crossstats' / filename).write_bytes(data)
        result['https'] = info
    except Exception as exc:
        result['https'] = {'started_at_utc': http_start, 'failed_at_utc': now(),
                           'error': type(exc).__name__ + ': ' + str(exc)}
    return result


def main():
    queue = (PRIVATE / 'inputs/terra_a_2019.csv').read_bytes()
    if sha(queue) != QUEUE_SHA256:
        raise ValueError('хеш очереди не совпал')
    rows = list(csv.DictReader(io.StringIO(queue.decode())))
    days = sorted({row['lag'] for row in rows})
    if len(rows) != 218 or len(days) != 12:
        raise ValueError('неверная очередь')
    target = PRIVATE / 'crossstats/receipts.json'
    if target.exists():
        raise FileExistsError('снимок уже получен, повтор запроса не запускается')
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(get_day, days))
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    for r in records:
        print(r['day'], 'ftp', r['ftp'].get('sha256', r['ftp'].get('error')),
              'https', r['https'].get('sha256', r['https'].get('error')))


if __name__ == '__main__':
    main()
