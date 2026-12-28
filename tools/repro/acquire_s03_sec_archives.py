"""Retrieve the pinned SEC quarterly archives without overwriting existing inputs."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
from http.client import IncompleteRead
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / 'research/stages/s03/sec_quarter_audit/full_replay/wayback/sources.json'
SEC_PATH = 'https://www.sec.gov/files/dera/data/financial-statement-data-sets/'


def verify(path, expected):
    if not path.is_file() or path.stat().st_size != expected['bytes']:
        raise ValueError(f'Size mismatch or missing file: {path}')
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != expected['sha256']:
            raise ValueError(f'SHA-256 mismatch: {path}')


def append_archive(url, path, size):
    offset = path.stat().st_size
    headers = {'User-Agent': 'Public research archive verification'}
    if offset:
        headers['Range'] = f'bytes={offset}-'
    with urlopen(Request(url, headers=headers), timeout=90) as response, path.open('ab') as stream:
        if urlparse(response.url).hostname not in {'www.sec.gov', 'web.archive.org'}:
            raise ValueError(f'Unexpected download host: {response.url}')
        if offset and (response.status != 206 or response.headers.get('Content-Range') !=
                       f'bytes {offset}-{size - 1}/{size}'):
            raise ValueError(f'Invalid continuation response for {url}')
        remaining = size - offset
        while remaining:
            chunk = response.read1(min(1024 * 1024, remaining))
            if not chunk:
                raise ConnectionError(f'Truncated archive: {url}')
            stream.write(chunk)
            remaining -= len(chunk)
        if response.read(1):
            raise ValueError(f'Oversized archive: {url}')


def download(quarter, expected, directory):
    source = SEC_PATH + f'{quarter}.zip'
    url = expected['replay_url']
    if url != source and not re.fullmatch(r'https://web\.archive\.org/web/\d{14}id_/' + re.escape(source), url):
        raise ValueError(f'Unexpected recorded source for {quarter}')
    destination = directory / f'{quarter}.zip'
    if destination.exists():
        verify(destination, expected)
        return 'cached'
    with NamedTemporaryFile(dir=directory, prefix=f'.{quarter}-', suffix='.part', delete=False) as temporary:
        path = Path(temporary.name)
    try:
        for attempt in range(3):
            try:
                append_archive(url, path, expected['bytes'])
                break
            except HTTPError:
                raise
            except (URLError, IncompleteRead, ConnectionError, TimeoutError):
                if path.stat().st_size == expected['bytes']:
                    break
                if attempt == 2:
                    raise
        verify(path, expected)
        try:
            destination.hardlink_to(path)
        except FileExistsError:
            verify(destination, expected)
        return 'verified'
    finally:
        path.unlink(missing_ok=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--zip-dir', required=True, type=Path)
    parser.add_argument('--quarter', action='append', help='select one or more quarters, for example 2018q1')
    parser.add_argument('--check', action='store_true', help='verify local archives without network access')
    parser.add_argument('--jobs', type=int, choices=range(1, 6), default=2)
    args = parser.parse_args()
    entries = json.loads(MANIFEST.read_bytes())['archives']
    if any(not re.fullmatch(r'\d{4}q[1-4]', entry) for entry in entries):
        parser.error('invalid archive key in source manifest')
    quarters = args.quarter or list(entries)
    if set(quarters) - entries.keys():
        parser.error('quarter is outside the pinned source manifest')
    if not args.check:
        args.zip_dir.mkdir(parents=True, exist_ok=True)
    def acquire(quarter):
        entry = entries[quarter]
        try:
            if args.check:
                verify(args.zip_dir / f'{quarter}.zip', entry)
                return quarter, 'verified'
            return quarter, download(quarter, entry, args.zip_dir)
        except (OSError, IncompleteRead, ValueError) as exc:
            raise RuntimeError(f'{quarter}: {exc}') from exc

    try:
        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            for quarter, status in executor.map(acquire, dict.fromkeys(quarters)):
                print(f'{quarter}: {status}', flush=True)
    except RuntimeError as exc:
        parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
