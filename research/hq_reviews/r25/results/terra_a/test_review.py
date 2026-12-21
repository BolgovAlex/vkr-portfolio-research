#!/usr/bin/env python3
"""Synthetic regression tests for localized pilot and R21 admission errors."""
import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('r25_terra_a',Path(__file__).with_name('run.py'))
r=importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def save(path,fields,values):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=fields,lineterminator='\n')
        writer.writeheader()
        writer.writerows(values)


def read(path):
    with path.open(newline='',encoding='utf-8') as f:
        reader=csv.DictReader(f)
        return reader.fieldnames,list(reader)


class PilotIsolation(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.lookup={}
        self.verified={}
        self.windows={'2019-12-31':{'execution':'2020-01-02'},'2020-01-31':{'execution':'2020-02-03'}}
        for model,count in [('H',22),('B',20),('M',22)]:
            submitted=[]
            fills=[]
            for i in range(count):
                sid=f'CUSIP.{model}{i:02}'
                common=dict(model=model,signal='2019-12-31',execution='2020-01-02',security_id=sid)
                submitted.append(common|dict(held_at_signal='0',signed_order='3',signal_mark_usd='100',order_limit_usd='101'))
                fills.append(common|dict(archived_fill='3',fill_price_usd='100',commission_usd='0.09'))
                key=('2019-12-31','2020-01-02',sid)
                self.lookup[key]=dict(admissible='OK',admissible_close_usd='100')
            a,b=r.PILOT+model+'/submitted.csv',r.PILOT+model+'/fills.csv'
            save(self.root/a,['model','signal','execution','security_id','held_at_signal','signed_order','signal_mark_usd','order_limit_usd'],submitted)
            save(self.root/b,['model','signal','execution','security_id','archived_fill','fill_price_usd','commission_usd'],fills)
            self.verified[a]=self.verified[b]={'status':'OK'}

    def compare(self):
        issues=[]
        checks=r.compare_pilot(self.root,self.lookup,self.verified,issues,self.windows)
        return checks,issues

    def test_duplicates_missing_and_invalid_quantities_are_local(self):
        for name in ('submitted.csv','fills.csv'):
            for mutation in ('duplicate','missing','invalid_quantity'):
                with self.subTest(name=name,mutation=mutation):
                    path=self.root/r.PILOT/'H'/name
                    fields,original=read(path)
                    changed=[row.copy() for row in original]
                    key=changed[0]['security_id']
                    if mutation=='duplicate':
                        changed.append(changed[0].copy())
                        reason='PILOT_DUPLICATE_KEY'
                    elif mutation=='missing':
                        changed.pop(0)
                        reason='PILOT_MISSING_SUBMITTED' if name=='submitted.csv' else 'PILOT_MISSING_FILL'
                    else:
                        changed[0]['signed_order' if name=='submitted.csv' else 'archived_fill']='bad'
                        reason='INVALID_ORDER_OR_FILL_QUANTITY'
                    save(path,fields,changed)
                    checks,issues=self.compare()
                    affected=[row for row in checks if row['model']=='H' and row['security_id']==key]
                    self.assertEqual(len(checks),64)
                    self.assertEqual((len(affected),affected[0]['status'],affected[0]['reason']),(1,'STOP',reason))
                    self.assertEqual(sum(row['status']=='OK' for row in checks),63)
                    self.assertTrue(any(x['security_id']==key and x['reason']==reason for x in issues))
                    save(path,fields,original)

    def test_missing_in_both_files_remains_unlocated_not_zero(self):
        for name in ('submitted.csv','fills.csv'):
            path=self.root/r.PILOT/'H'/name
            fields,data=read(path)
            data.pop(0)
            save(path,fields,data)
        checks,issues=self.compare()
        self.assertEqual(len(checks),63)
        self.assertTrue(all(row['status']=='OK' for row in checks))
        self.assertEqual(sum(x['reason']=='PILOT_ROW_COUNT_MISMATCH' and x['model']=='H' for x in issues),2)
        self.assertTrue(all(x['status']=='STOP' for x in issues))

    def test_missing_one_book_file_preserves_other_books(self):
        (self.root/r.PILOT/'H'/'submitted.csv').unlink()
        checks,issues=self.compare()
        self.assertEqual(len(checks),42)
        self.assertEqual({row['model'] for row in checks},{'B','M'})
        self.assertTrue(all(row['status']=='OK' for row in checks))
        self.assertTrue(any(x['reason'].startswith('PILOT_SOURCE_UNREADABLE') and x['model']=='H' for x in issues))

    def test_wrong_model_does_not_duplicate_valid_key(self):
        path=self.root/r.PILOT/'H'/'submitted.csv'
        fields,data=read(path)
        added=data[0].copy()
        added['model']='B'
        data.append(added)
        save(path,fields,data)
        checks,issues=self.compare()
        keys=[(x['model'],x['signal'],x['date'],x['security_id']) for x in checks]
        self.assertEqual(len(checks),64)
        self.assertEqual(len(keys),len(set(keys)))
        self.assertTrue(all(x['status']=='OK' for x in checks))
        self.assertTrue(any(x['reason']=='PILOT_MODEL_MISMATCH:B' and x['model']=='B' and
                            x['security_id']==added['security_id'] for x in issues))


class R21Admission(unittest.TestCase):
    def test_matching_raw_price_cannot_hide_unknown_admission(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            lookup={}
            verified={}
            for signal,d in [('2019-12-31','2020-01-02'),('2020-01-31','2020-02-03')]:
                rel=r.R21+signal+'/closes.csv'
                save(root/rel,['date','security_id','close_usd','status'],[
                    dict(date=d,security_id='CUSIP.X',close_usd='100',status='conditional_nominal_vendor_close')])
                verified[rel]={'status':'OK'}
                raw=dict(quote_status='conditional_nominal_vendor_close',nominal_close_candidate_usd=100,
                         share_factor_from_anchor=1,cash_failure=(signal=='2019-12-31'),basis_failure=False)
                lookup[(signal,d,'CUSIP.X')]=r.output_row((signal,d,'CUSIP.X'),[raw])
            issues=[]
            checked=r.compare_r21(root,lookup,verified,issues)
            self.assertEqual(len(checked),2)
            self.assertEqual(sum(x['status']=='OK' for x in checked),1)
            self.assertTrue(any(x['status']=='STOP' and x['reason']=='R21_ADMISSION_MISMATCH' for x in checked))
            self.assertTrue(any(x['signal']=='2019-12-31' and x['security_id']=='CUSIP.X' and
                                x['reason']=='R21_ADMISSION_MISMATCH' for x in issues))


if __name__=='__main__':
    unittest.main(verbosity=2)
