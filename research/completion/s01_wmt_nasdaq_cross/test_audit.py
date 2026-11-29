import gzip
from pathlib import Path
import subprocess
import tempfile
import unittest
import audit

HERE = Path(__file__).resolve().parent


def msg(kind, size, loc=1, ts=0):
    p = bytearray(size); p[0] = ord(kind); put(p, 1, 2, loc); put(p, 5, 6, ts); return p


def put(p, off, size, value):
    p[off:off+size] = value.to_bytes(size, 'big')


def frame(p):
    return len(p).to_bytes(2, 'big') + p


def sample():
    pieces = []
    p=msg('S',12); p[11]=ord('O'); pieces.append(frame(p))
    for loc, name in [(1,b'WMT     '),(2,b'ZERO    '),(3,b'BROKEN  '),(4,b'AMBIG   '),(5,b'AMBIG   ')]:
        p=msg('R',39,loc,10); p[11:19]=name; p[19]=ord('Q'); p[29]=ord('P'); pieces.append(frame(p))
    p=msg('H',25,1,20); p[11:19]=b'WMT     '; p[19]=ord('T'); p[21:25]=b'    '; pieces.append(frame(p))
    for loc,name,price,vol,match in [(1,b'WMT     ',123456,100,10),(2,b'ZERO    ',0,100,11),(3,b'BROKEN  ',10000,100,12)]:
        p=msg('Q',40,loc,30); put(p,11,8,vol); p[19:27]=name; put(p,27,4,price); put(p,31,8,match); p[39]=ord('C'); pieces.append(frame(p))
    p=msg('H',25,1,40); p[11:19]=b'WMT     '; p[19]=ord('H'); p[21:25]=b'T1  '; pieces.append(frame(p))
    p=msg('B',19); put(p,11,8,12); pieces.append(frame(p))
    p=msg('S',12); p[11]=ord('C'); pieces.append(frame(p))
    return b''.join(pieces)


class ParserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.exe=Path(cls.tmp.name)/'extract'
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(HERE/'extract.c'),'-lz','-o',str(cls.exe)],check=True)

    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()

    def run_parser(self,payload):
        file=Path(self.tmp.name)/'test.gz'; file.write_bytes(payload)
        return subprocess.run([str(self.exe),str(file)],capture_output=True,text=True)

    def test_positive_zero_broken_ambiguous_and_missing(self):
        p=self.run_parser(gzip.compress(sample())); self.assertEqual(p.returncode,0,p.stderr)
        names=['WMT','ZERO','BROKEN','AMBIG','MISSING']; rows=[{'security_id':'CUSIP.931142103' if n=='WMT' else n,'ticker':n} for n in names]
        result=audit.summarize(p.stdout.splitlines(),rows)
        self.assertEqual(result['counts']['directory_status'],{'unique_R':3,'ambiguous_R':1,'missing_R':1})
        self.assertEqual([x['cross_status'] for x in result['issues']], ['positive_unbroken_Q','zero_price_or_shares_Q','only_broken_Q','unknown_ambiguous_R','unknown_no_R'])
        self.assertEqual(result['wmt']['last_H_before_each_Q'][0]['state'],'T')
        self.assertEqual(result['wmt']['closing_crosses'][0]['price_raw_1e4_usd'],123456)
        self.assertFalse(result['wmt']['closing_crosses'][0]['broken'])

    def test_truncation_crc_and_framing(self):
        data=gzip.compress(sample())
        self.assertNotEqual(self.run_parser(data[:-4]).returncode,0)
        bad=bytearray(data); bad[-8]^=1
        self.assertNotEqual(self.run_parser(bytes(bad)).returncode,0)
        self.assertNotEqual(self.run_parser(gzip.compress(sample()[:-14])).returncode,0)
        self.assertNotEqual(self.run_parser(gzip.compress(sample()+b'\x00')).returncode,0)


if __name__ == '__main__': unittest.main()
