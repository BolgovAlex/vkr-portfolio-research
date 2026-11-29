import csv
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from coverage import evaluate
from scanner import read_events
from test_scanner import fixture
import run

HERE=Path(__file__).resolve().parent


class IntegrationTests(unittest.TestCase):
    def test_frozen_reader_and_synthetic_full_chain(self):
        run.check_reader()
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            tmp=Path(tmp);exe=tmp/'extract';sample=tmp/'sample.gz'
            subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(HERE/'extract.c'),'-lz','-o',str(exe)],check=True)
            sample.write_bytes(gzip.compress(fixture()))
            with (HERE/'universe.csv').open(newline='') as f: universe=list(csv.DictReader(f))
            events,meta=read_events(exe,sample,{r['ticker'] for r in universe})
            coverage=evaluate(universe,events); rows={r['ticker']:r for r in coverage['rows']}
            self.assertEqual(meta['Q_closing_C'],3)
            self.assertEqual(rows['AAPL']['q_status'],'matching_b')
            self.assertEqual(rows['AAPL']['crosses'][0]['last_h_before_q']['state'],'T')
            self.assertEqual(rows['MSFT']['q_status'],'positive')
            self.assertEqual(rows['NVDA']['directory_status'],'missing')
            result={'coverage':coverage,'fixed_four':{k:rows[k] for k in run.TARGETS},
                    'source':{'archive_bytes':1,'archive_sha256':'test'},
                    'flow':{'records':10,'Q_all':3,'Q_closing_C':3,'B_all':1},
                    'class_b_diagnostics':{'rows':[{'cohort_ticker':'BF-B','proposed_itch_symbol':'BF.B','directory_symbol_observed':False},
                                                   {'cohort_ticker':'BRK-B','proposed_itch_symbol':'BRK.B','directory_symbol_observed':False}]}}
            (tmp/'result.json').write_text(json.dumps(result))
            shutil.copy(HERE/'universe.csv',tmp/'universe.csv')
            shutil.copy(HERE/'universe-receipt.json',tmp/'universe-receipt.json')
            shutil.copy(HERE/'verify_result.py',tmp/'verify_result.py')
            checked=subprocess.run([sys.executable,'-B',str(tmp/'verify_result.py')],capture_output=True,text=True)
            self.assertEqual(checked.returncode,0,checked.stderr)
            shutil.copy(HERE/'report.py',tmp/'report.py')
            rendered=subprocess.run([sys.executable,'-B',str(tmp/'report.py')],capture_output=True,text=True)
            self.assertEqual(rendered.returncode,0,rendered.stderr)
            self.assertIn('15,0000',rendered.stdout)
            self.assertIn('совпавший B',rendered.stdout)


if __name__=='__main__': unittest.main()
