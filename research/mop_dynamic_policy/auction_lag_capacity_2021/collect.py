"""Capture a single Nasdaq CrossStats file per presignal session."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from ftplib import FTP, all_errors
from hashlib import sha256
from io import BytesIO
import csv
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from research.mop_dynamic_policy.transfer_auction_inputs_2021 import run as previous


HERE = Path(__file__).resolve().parent
ZIP_PATH = HERE / 'presignal_crossstats.zip'
SOURCES = HERE / 'sources.json'
FTP_HOST = 'ftp.nasdaqtrader.com'
FTP_DIRECTORY = '/Files/crosses'


def presignal_dates():
    with previous.cross.CALENDAR.open(newline='', encoding='utf-8') as stream:
        dates = [row['session_date'] for row in csv.DictReader(stream)]
    signals = previous.cross.load_json(previous.TRANSFER)['signals']
    dates_by_signal = {d: dates[i - 1] for i, d in enumerate(dates) if d in signals}
    if len(dates_by_signal) != 12:
        raise ValueError('Ожидалось двенадцать дат до сигнала')
    return dates_by_signal


def capture(day):
    name = f"CrossStats{day.replace('-', '')}.txt"
    url = f'ftp://{FTP_HOST}{FTP_DIRECTORY}/{name}'
    attempts = []
    for attempt in range(1, 3):
        started = datetime.now(timezone.utc).isoformat(timespec='seconds')
        try:
            with FTP(FTP_HOST, timeout=12) as ftp:
                ftp.login()
                target = BytesIO()
                transfer = ftp.retrbinary(f'RETR {FTP_DIRECTORY}/{name}', target.write)
            payload = target.getvalue()
            receipt = {'date': day, 'file': name, 'url': url, 'bytes': len(payload),
                       'sha256': sha256(payload).hexdigest(), 'published_at_utc': None}
            previous.cross.cross_report(payload, receipt)
        except (*all_errors, ValueError) as error:
            attempts.append({'attempt': attempt, 'started_at_utc': started, 'result': str(error)})
        else:
            attempts.append({'attempt': attempt, 'started_at_utc': started, 'result': transfer})
            receipt['retrieved_at_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
            return receipt | {'attempts': attempts}, payload
    return {'date': day, 'file': name, 'url': url, 'bytes': 0, 'sha256': None,
            'published_at_utc': None, 'retrieved_at_utc': None, 'attempts': attempts}, None


def main():
    if ZIP_PATH.exists() or SOURCES.exists():
        raise FileExistsError('Снимок уже сохранен')
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(capture, sorted(presignal_dates().values())))
    with ZipFile(ZIP_PATH, 'w') as archive:
        for receipt, payload in results:
            if payload is not None:
                member = ZipInfo(receipt['file'])
                archive.writestr(member, payload, compress_type=ZIP_DEFLATED)
    content = json.dumps([receipt for receipt, _ in results], ensure_ascii=False, indent=2)
    SOURCES.write_text(content + '\n', encoding='utf-8')
    print(f'Сохранено {sum(payload is not None for _, payload in results)} из {len(results)} файлов')


if __name__ == '__main__':
    main()
