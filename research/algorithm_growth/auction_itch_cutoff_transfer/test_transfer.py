import gzip
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BASE = HERE.parent/'auction_itch_cutoff_coverage'
sys.path.insert(0, str(BASE))
from test_extract import build
from run import decode, summarize


class TestReuse(unittest.TestCase):
    def test_old_parser_and_cutoffs(self):
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            tmp = Path(tmp)
            exe = tmp/'extract'
            subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(BASE/'extract.c'),'-lz','-o',str(exe)],check=True)
            f = tmp/'fixture.gz'
            f.write_bytes(gzip.compress(build()))
            proc = subprocess.run([str(exe),str(f)],capture_output=True,text=True,check=True)
            row = decode(proc.stdout.splitlines()[1])
            self.assertEqual(row['before_155800']['paired_shares'], 104)
            self.assertEqual(row['at_155759']['paired_shares'], 104)
            self.assertEqual(row['last_before_q']['paired_shares'], 106)
            self.assertEqual(row['ties_before_q'], 1)

    def test_shared_metric_uses_separate_denominators(self):
        rows = []
        for ref, vol in ((0,0), (10010,95)):
            item = {'reference_price_raw_1e4':ref,'reference_minus_q_price_raw_1e4':ref-10000,
                    'paired_shares':vol,'paired_minus_q_shares':vol-100}
            row = {'q_price_raw_1e4':10000,'q_shares':100}
            for name in ('at_1555','at_155730','at_155755','at_155759','before_155800','at_155955','last_before_q'):
                row[name] = item
            rows.append(row)
        metric = summarize(rows)['before_155800']
        self.assertEqual(metric['reference_price_match']['denominator'], 1)
        self.assertEqual(metric['paired_volume_match']['denominator'], 2)
        self.assertEqual(metric['zero_paired_observed'], 1)


if __name__ == '__main__':
    unittest.main()
