import gzip
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SYMBOLS = (b'AAPL    ', b'MSFT    ', b'NVDA    ', b'AMZN    ')
Q = 57600000001000


def value(buf, offset, length, n):
    buf[offset:offset + length] = n.to_bytes(length, 'big')


def message(kind, size, locate=0, timestamp=0):
    p = bytearray(size)
    p[0] = ord(kind)
    value(p, 1, 2, locate)
    value(p, 5, 6, timestamp)
    return p


def frame(p):
    return len(p).to_bytes(2, 'big') + p


def fixture(corrupt_mapping=False, nonmonotone=False, custom_times=None):
    messages = []
    for k, symbol in enumerate(SYMBOLS):
        p = message('R', 39, k + 1)
        p[11:19] = symbol
        messages.append(frame(p))
    times = custom_times if custom_times is not None else [57300000000000, 57595000000000, 57599999999999]
    if nonmonotone:
        times[1], times[2] = times[2], times[1]
    for k, symbol in enumerate(SYMBOLS):
        for index, ts in enumerate(times):
            p = message('I', 50, k + 2 if corrupt_mapping and k == 0 else k + 1, ts)
            value(p, 11, 8, 100 + index)
            value(p, 19, 8, 10 + index)
            p[27] = ord('B')
            p[28:36] = symbol
            value(p, 44, 4, 10000 + index)
            p[48] = ord('C')
            messages.append(frame(p))
        p = message('Q', 40, k + 1, Q)
        value(p, 11, 8, 150)
        p[19:27] = symbol
        value(p, 27, 4, 10010)
        value(p, 31, 8, 1234 + k)
        p[39] = ord('C')
        messages.append(frame(p))
    p = message('S', 12)
    p[11] = ord('C')
    return b''.join(messages + [frame(p)])


class TestExtract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(dir=HERE)
        cls.executable = Path(cls.work.name) / 'extract'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(HERE / 'extract.c'), '-lz', '-o', str(cls.executable)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def extract(self, raw, truncated=False):
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            f = Path(tmp) / 'test.gz'
            packed = gzip.compress(raw)
            f.write_bytes(packed[:-4] if truncated else packed)
            return subprocess.run([str(self.executable), str(f), *([str(Q)] * 4)], text=True, capture_output=True)

    def test_snapshots_and_fields(self):
        p = self.extract(fixture())
        self.assertEqual(p.returncode, 0, p.stderr)
        result = json.loads(p.stdout)
        for row in result['symbols']:
            self.assertEqual(row['count_i_before_q'], 3)
            self.assertEqual(row['at_1555']['paired_shares'], 100)
            self.assertEqual(row['at_155955']['paired_shares'], 101)
            self.assertEqual(row['last_before_q']['paired_shares'], 102)
            self.assertEqual(row['last_before_q']['direction'], 'B')

    def test_strict_q_and_missing_slices(self):
        p = self.extract(fixture(custom_times=[Q - 1, Q]))
        self.assertEqual(p.returncode, 0, p.stderr)
        for row in json.loads(p.stdout)['symbols']:
            self.assertEqual(row['count_i_before_q'], 1)
            self.assertIsNone(row['at_1555'])
            self.assertIsNone(row['at_155955'])
            self.assertEqual(row['last_before_q']['time_ns'], Q - 1)

    def test_mapping_and_monotonicity(self):
        self.assertNotEqual(self.extract(fixture(corrupt_mapping=True)).returncode, 0)
        self.assertNotEqual(self.extract(fixture(nonmonotone=True)).returncode, 0)

    def test_truncated_gzip_rejected(self):
        self.assertNotEqual(self.extract(fixture(), truncated=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
