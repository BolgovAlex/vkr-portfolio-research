"""Скачать 24 замороженных файла дневных отметок CTA с проверкой SHA-256."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from ftplib import FTP, error_temp
from hashlib import file_digest
import json
from pathlib import Path
from time import sleep


HERE = Path(__file__).resolve().parent


def matches(path, receipt):
    if not path.exists() or path.stat().st_size != receipt['bytes']:
        return False
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest() == receipt['sha256']


def receive(folder, receipt):
    path = folder / receipt['file']
    if matches(path, receipt):
        return path.name
    partial = path.with_suffix('.part')
    for attempt in range(8):
        try:
            with FTP('ftp.nyse.com', timeout=30) as client:
                client.login()
                client.cwd('/cts_summary_files')
                client.voidcmd('TYPE I')
                size = client.size(path.name)
                if size != receipt['bytes']:
                    raise ValueError(f'FTP сейчас содержит другой размер {path.name}')
                offset = partial.stat().st_size if partial.exists() else 0
                if offset >= size and not matches(partial, receipt):
                    partial.unlink()
                    offset = 0
                if offset != size:
                    with partial.open('ab') as stream:
                        client.retrbinary(f'RETR {path.name}', stream.write, blocksize=262144, rest=offset or None)
            if not matches(partial, receipt):
                raise ValueError(f'Отпечаток файла изменился: {path.name}')
            partial.replace(path)
            return path.name
        except (error_temp, EOFError, OSError):
            if attempt == 7:
                raise
            sleep(min(2 + attempt, 10))
    raise RuntimeError(path.name)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    args = parser.parse_args()
    args.raw.mkdir(parents=True, exist_ok=True)
    receipts = json.loads((HERE / 'prices_evidence.json').read_text())['cta_source_receipts']
    with ThreadPoolExecutor(max_workers=4) as pool:
        for filename in pool.map(lambda receipt: receive(args.raw, receipt), receipts.values()):
            print(filename, flush=True)


if __name__ == '__main__':
    main()
