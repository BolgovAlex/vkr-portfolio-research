import gzip
from pathlib import Path
import subprocess
import tempfile
import unittest

from scanner import read_events

HERE=Path(__file__).resolve().parent


def put(p,offset,size,x):
    p[offset:offset+size]=x.to_bytes(size,'big')


def rec(kind,size,loc=0,ns=0):
    p=bytearray(size); p[0]=ord(kind); put(p,1,2,loc); put(p,5,6,ns); return p


def frame(p):
    return len(p).to_bytes(2,'big')+p


def fixture(bad_h=False):
    parts=[]
    p=rec('S',12);p[11]=ord('O');parts.append(frame(p))
    for i,name in enumerate(('AAPL','MSFT','WMT'),1):
        p=rec('R',39,i,1);p[11:19]=name.ljust(8).encode();p[19]=ord('Q');p[29]=ord('P');parts.append(frame(p))
        p=rec('H',25,i,2);p[11:19]=name.ljust(8).encode();p[19]=ord('T');p[21:25]=b'    '
        if bad_h and i==1: p=p[:-1]
        parts.append(frame(p))
        p=rec('Q',40,i,3);put(p,11,8,100);p[19:27]=name.ljust(8).encode();put(p,27,4,150000);put(p,31,8,1000+i);p[39]=ord('C');parts.append(frame(p))
    p=rec('B',19);put(p,11,8,1001);parts.append(frame(p))
    p=rec('S',12);p[11]=ord('C');parts.append(frame(p))
    return b''.join(parts)


class ScannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(dir=HERE); cls.path=Path(cls.tmp.name); cls.exe=cls.path/'extract'
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(HERE/'extract.c'),'-lz','-o',str(cls.exe)],check=True)

    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()

    def test_all_h_and_filter(self):
        path=self.path/'test.gz';path.write_bytes(gzip.compress(fixture()))
        events,meta=read_events(self.exe,path,{'AAPL','MSFT'})
        self.assertEqual(meta['trading_action_messages'],3)
        self.assertEqual(meta['retained_trading_actions'],2)
        self.assertEqual({e['symbol'] for e in events if e['type']=='H'},{'AAPL','MSFT'})
        self.assertEqual(meta['Q_closing_C'],3)
        self.assertEqual([e['match_id'] for e in events if e['type']=='B'],[1001])

    def test_truncated_gzip_rejected(self):
        path=self.path/'bad.gz';path.write_bytes(gzip.compress(fixture())[:-4])
        with self.assertRaisesRegex(ValueError,'full tape reader failed'):
            read_events(self.exe,path,{'AAPL'})

    def test_bad_h_length_rejected(self):
        path=self.path/'badlen.gz';path.write_bytes(gzip.compress(fixture(bad_h=True)))
        with self.assertRaisesRegex(ValueError,'full tape reader failed'):
            read_events(self.exe,path,{'AAPL'})


if __name__=='__main__': unittest.main()
