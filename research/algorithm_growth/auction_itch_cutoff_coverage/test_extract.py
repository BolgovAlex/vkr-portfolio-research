import gzip
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import run

HERE = Path(__file__).resolve().parent
NS = 10**9


def put(p, offset, size, value):
    p[offset:offset+size] = value.to_bytes(size, 'big')


def msg(kind, size, locate=1, ts=0):
    p = bytearray(size)
    p[0] = ord(kind)
    put(p, 1, 2, locate)
    put(p, 5, 6, ts)
    return p


def framed(p):
    return len(p).to_bytes(2, 'big') + p


def build(malformed=False, monotone=True):
    pieces = []
    p = msg('S', 12); p[11] = ord('O'); pieces.append(framed(p))
    p = msg('R', 39); p[11:19] = b'TEST    '; p[19] = ord('Q'); p[29] = ord('P'); pieces.append(framed(p))
    times = [57300*NS, 57450*NS, 57475*NS, 57479*NS, 57479*NS, 57480*NS, 57595*NS, 57600*NS, 57600*NS]
    if not monotone:
        times[1], times[2] = times[2], times[1]
    for k, ts in enumerate(times):
        p = msg('I', 49 if malformed and k == 0 else 50, ts=ts)
        put(p, 11, 8, 100+k); put(p, 19, 8, 20+k); p[27] = ord('B'); p[28:36] = b'TEST    '
        put(p, 44, 4, 10000+k); p[48] = ord('C'); pieces.append(framed(p))
    p = msg('Q', 40, ts=57600*NS); put(p, 11, 8, 150); p[19:27] = b'TEST    '; put(p, 27, 4, 10010); put(p, 31, 8, 99); p[39] = ord('C'); pieces.append(framed(p))
    p = msg('S', 12); p[11] = ord('C'); pieces.append(framed(p))
    return b''.join(pieces)


class TestParser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir=HERE)
        cls.exe = Path(cls.tmp.name) / 'extract'
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(HERE/'extract.c'),'-lz','-o',str(cls.exe)],check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def execute(self, payload, truncated=False):
        f = Path(self.tmp.name) / 'data.gz'
        data = gzip.compress(payload)
        f.write_bytes(data[:-4] if truncated else data)
        return subprocess.run([str(self.exe),str(f)],capture_output=True,text=True)

    def test_exact_cutoffs_ties_and_strict_q(self):
        p=self.execute(build())
        self.assertEqual(p.returncode,0,p.stderr)
        row=run.decode(p.stdout.splitlines()[1])
        self.assertEqual([row[k]['paired_shares'] for k in run.CUTS], [100,101,102,104,104,106,106])
        self.assertEqual(row['ties_before_q'],1)
        self.assertEqual(row['last_before_q']['time_ns'],57595*NS)

    def test_invalid_lengths_order_and_truncated_gzip(self):
        self.assertNotEqual(self.execute(build(malformed=True)).returncode,0)
        self.assertNotEqual(self.execute(build(monotone=False)).returncode,0)
        self.assertNotEqual(self.execute(build(),truncated=True).returncode,0)

    def test_zero_price_missing_pairs_and_zero_paired(self):
        def item(ref,paired):
            return {'reference_price_raw_1e4': ref, 'reference_minus_q_price_raw_1e4': ref-10000, 'paired_shares': paired, 'paired_minus_q_shares': paired-100}
        a={'q_price_raw_1e4':10000,'q_shares':100}; b=dict(a); c=dict(a)
        for k in run.CUTS:
            a[k]=item(0,0); b[k]=item(10010,95); c[k]=None
        result=run.summarize([a,b,c])['at_1555']
        self.assertEqual(result['available_i'], {'count':2,'denominator':3,'share':'0.666667'})
        self.assertEqual(result['reference_price_match']['denominator'],1)
        self.assertEqual(result['absolute_volume_relative_error']['n'],2)
        self.assertEqual(result['zero_paired_observed'],1)
        self.assertEqual(result['absolute_price_error_bps']['median'],'10.000000')
        self.assertEqual(result['absolute_volume_error_gt_10pct']['count'],1)


if __name__=='__main__':
    unittest.main()
