"""Independent synthetic message/book row swap with a newly pinned hash."""
import hashlib
import io
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo


class MemoryFile:
    def __init__(self, data=b''):
        self.data = data

    @contextmanager
    def open(self, mode):
        with io.BytesIO(self.data if mode == 'rb' else b'') as stream:
            yield stream
            if mode == 'wb':
                self.data = stream.getvalue()

    def is_file(self):
        return True

    def stat(self):
        return SimpleNamespace(st_size=len(self.data))


class MemoryDirectory:
    def __init__(self):
        self.files = {}

    def __truediv__(self, name):
        return self.files.setdefault(name, MemoryFile())


def book(bid_shares):
    fields = [1000100, 100, 999900, bid_shares] + [9999999999, 0, -9999999999, 0] * 9
    return (','.join(map(str, fields)) + '\n').encode()


def inspect(candidate, sizes):
    messages = (b'35999.999999999999,5,1,1,999900,1\n'
                b'36000,1,2,10,999900,1\n'
                b'36000,2,2,5,999900,1\n'
                b'43200,1,3,4,999900,1\n'
                b'55801,5,1,1,999900,1\n')
    stem = 'AMZN_2012-06-21_34200000_57600000_'
    with io.BytesIO() as raw:
        with ZipFile(raw, 'w') as archive:
            archive.writestr(ZipInfo(stem + 'message_10.csv'), messages)
            archive.writestr(ZipInfo(stem + 'orderbook_10.csv'), b''.join(map(book, sizes)))
        blob = raw.getvalue()
    pin = (len(blob), hashlib.sha256(blob).hexdigest(), len(sizes), '', '')
    with patch.dict(candidate, SOURCES={'AMZN': pin},
                    ZipFile=lambda entry: ZipFile(io.BytesIO(entry.data))):
        assert candidate['sha_file'](MemoryFile(blob)) == pin[1]
        print('ZIP admitted by synthetic size/SHA', pin[0], pin[1])
        return candidate['inspect_archive']('AMZN', MemoryFile(blob), MemoryDirectory())


def main():
    path = 'research/hq_reviews/r23/results/terra_a/run.py'
    if len(sys.argv) > 2:
        raise SystemExit('usage: review_mutation.py [REVISION]')
    if len(sys.argv) == 2:
        code = subprocess.check_output(['git', 'show', f'{sys.argv[1]}:{path}'])
    else:
        code = Path(__file__).with_name('run.py').read_bytes()
    candidate = {'__name__': 'r23_review'}
    exec(compile(code, path, 'exec'), candidate)
    snapshots, _, receipt = inspect(candidate, [100, 110, 105, 109, 109])
    assert (receipt['events'], receipt['visible_transition_checks'], receipt['prefix_rows']) == (5, 3, 3)
    assert snapshots[36000 * 10**9]['row'] == 1
    assert snapshots[36000 * 10**9 + 100_000_000]['row'] == 3
    print('PASS clean paired stream, exact-boundary exclusion, row order and physical prefix')
    try:
        inspect(candidate, [100, 105, 110, 109, 109])
    except candidate['Stop'] as error:
        assert str(error) == 'AMZN message/book transition'
        print('PASS swapped rows 2 and 3: STOP', error)
    else:
        raise AssertionError('swapped rows were accepted')


if __name__ == '__main__':
    main()
