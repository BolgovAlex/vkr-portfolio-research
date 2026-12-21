#!/usr/bin/env python3
"""Synthetic tests for R25 price admission and reference comparisons."""
import csv
import datetime
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('r25_terra_a',Path(__file__).with_name('run.py'))
r=importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def row(**changes):
    value=dict(quote_status='conditional_nominal_vendor_close',nominal_close_candidate_usd=100.25,
               share_factor_from_anchor=1.0,cash_failure=False,basis_failure=False)
    value.update(changes)
    return value


def csvfile(path, fields, records):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=fields,lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


class Admission(unittest.TestCase):
    def test_valid_is_conditional_not_actual_execution(self):
        actual=r.output_row(('2020-01-31','2020-02-03','CUSIP.X'),[row()])
        self.assertEqual((actual['admissible'],actual['source_close_usd'],actual['admissible_close_usd']),
                         ('OK','100.25','100.25'))
        self.assertEqual((actual['unit'],actual['unit_evidence']),('USD','nominal_close_candidate_usd'))

    def test_nonpositive_nonfinite_or_missing_prices_are_unknown(self):
        for p in (None,0,-1,float('nan'),float('inf'),float('-inf')):
            with self.subTest(p=p):
                actual=r.output_row(('2020-01-31','2020-02-03','CUSIP.X'),[row(nominal_close_candidate_usd=p)])
                self.assertEqual(actual['admissible'],'UNKNOWN')
                self.assertIn('INVALID_PRICE',actual['reason'])
                self.assertEqual(actual['admissible_close_usd'],'')

    def test_factor_and_flags_must_match_r21(self):
        for change,reason in [({'share_factor_from_anchor':2.0},'BASIS_CHANGE'),
                              ({'share_factor_from_anchor':0},'INVALID_SHARE_FACTOR'),
                              ({'share_factor_from_anchor':None},'INVALID_SHARE_FACTOR'),
                              ({'cash_failure':True},'CASH_FAILURE'),
                              ({'cash_failure':None},'CASH_FAILURE_UNKNOWN'),
                              ({'basis_failure':True},'BASIS_FAILURE'),
                              ({'basis_failure':None},'BASIS_FAILURE_UNKNOWN'),
                              ({'quote_status':'vendor_close'},'UNSUPPORTED_QUOTE_STATUS')]:
            with self.subTest(change=change):
                status,why=r.classify(row(**change))
                self.assertEqual(status,'UNKNOWN')
                self.assertIn(reason,why)

    def test_no_forward_fill_across_basis_change(self):
        good=r.output_row(('s','d1','x'),[row(nominal_close_candidate_usd=100.0)])
        changed=r.output_row(('s','d2','x'),[row(nominal_close_candidate_usd=50.0,share_factor_from_anchor=2.0)])
        missing=r.output_row(('s','d3','x'),[])
        self.assertEqual(good['admissible_close_usd'],'100.0')
        self.assertEqual(changed['source_close_usd'],'50.0')
        self.assertEqual(changed['admissible_close_usd'],'')
        self.assertEqual(missing['admissible_close_usd'],'')
        self.assertEqual(missing['reason'],'SOURCE_MISSING')

    def test_duplicate_never_selects_one_source_value(self):
        actual=r.output_row(('s','d','x'),[row(nominal_close_candidate_usd=10),row(nominal_close_candidate_usd=11)])
        self.assertEqual((actual['source_rows'],actual['admissible'],actual['reason']),(2,'UNKNOWN','SOURCE_DUPLICATE'))
        self.assertEqual((actual['source_close_usd'],actual['admissible_close_usd']),('',''))

    def test_filtered_parquet_excludes_other_sessions_and_securities(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            path=root/r.DAILY
            path.parent.mkdir(parents=True,exist_ok=True)
            records=[]
            for day,sid in [('2020-01-02','CUSIP.X'),('2020-01-03','CUSIP.X'),
                            ('2020-01-02','CUSIP.Y'),('2021-01-04','CUSIP.X')]:
                records.append(dict(signal_date=datetime.datetime(2019,12,31),
                    date=datetime.datetime.fromisoformat(day),security_id=sid,**row()))
            schema=pa.schema([('signal_date',pa.timestamp('ns')),('date',pa.timestamp('ns')),
                ('security_id',pa.string()),('nominal_close_candidate_usd',pa.float64()),
                ('quote_status',pa.string()),('share_factor_from_anchor',pa.float64()),
                ('cash_failure',pa.bool_()),('basis_failure',pa.bool_())])
            pq.write_table(pa.Table.from_pylist(records,schema=schema),path)
            key=('2019-12-31','2020-01-02','CUSIP.X')
            actual=r.parquet_rows(root,{'2019-12-31':{'end':'2020-01-31'}},
                                  {'2019-12-31':['CUSIP.X']},[key])
            self.assertEqual(list(actual),[key])
            self.assertEqual(len(actual[key]),1)

    def test_grid_short_or_bad_date_fails_closed(self):
        with self.assertRaises(r.Stop):
            r.validate_grid([],[],[],[])
        with self.assertRaises(r.Stop):
            r.day('2020-02-30')


class References(unittest.TestCase):
    def test_r21_all_keys_and_exact_decimal_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            lookup={}
            verified={}
            for signal,day in [('2019-12-31','2020-01-02'),('2020-01-31','2020-02-03')]:
                rel=r.R21+signal+'/closes.csv'
                csvfile(root/rel,['date','security_id','close_usd','status'],[
                    dict(date=day,security_id='CUSIP.X',close_usd='100.250',status='conditional_nominal_vendor_close')])
                verified[rel]={'status':'OK'}
                lookup[(signal,day,'CUSIP.X')]=r.output_row((signal,day,'CUSIP.X'),[row()])
            issues=[]
            checked=r.compare_r21(root,lookup,verified,issues)
            self.assertEqual(len(checked),2)
            self.assertFalse(issues)
            lookup[('2020-01-31','2020-02-03','CUSIP.X')]['source_close_usd']='100.26'
            issues=[]
            r.compare_r21(root,lookup,verified,issues)
            self.assertTrue(any(x['reason']=='PRICE_OR_STATUS_MISMATCH' and x['status']=='STOP' for x in issues))

    def test_pilot_price_and_inclusive_limits_without_new_trades(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            lookup={}
            verified={}
            for model,count in [('H',22),('B',20),('M',22)]:
                submitted=[]
                fills=[]
                for i in range(count):
                    sid=f'CUSIP.{model}{i:02}'
                    sign=1 if i%2==0 else -1
                    common=dict(model=model,signal='2019-12-31',execution='2020-01-02',security_id=sid)
                    submitted.append(common|dict(held_at_signal='5',signed_order=str(sign),signal_mark_usd='100',order_limit_usd='100.25'))
                    fills.append(common|dict(archived_fill=str(sign),fill_price_usd='401/4',commission_usd='0'))
                    key=('2019-12-31','2020-01-02',sid)
                    lookup[key]=r.output_row(key,[row()])
                a,b=r.PILOT+model+'/submitted.csv',r.PILOT+model+'/fills.csv'
                csvfile(root/a,['model','signal','execution','security_id','held_at_signal','signed_order','signal_mark_usd','order_limit_usd'],submitted)
                csvfile(root/b,['model','signal','execution','security_id','archived_fill','fill_price_usd','commission_usd'],fills)
                verified[a]=verified[b]={'status':'OK'}
            issues=[]
            checked=r.compare_pilot(root,lookup,verified,issues,{"2019-12-31":{"execution":"2020-01-02"},"2020-01-31":{"execution":"2020-02-03"}})
            self.assertEqual(len(checked),64)
            self.assertTrue(all(x['status']=='OK' for x in checked))
            self.assertFalse(issues)
            lookup[('2019-12-31','2020-01-02','CUSIP.H00')]=r.output_row(('2019-12-31','2020-01-02','CUSIP.H00'),[row(share_factor_from_anchor=2)])
            issues=[]
            checked=r.compare_pilot(root,lookup,verified,issues,{"2019-12-31":{"execution":"2020-01-02"},"2020-01-31":{"execution":"2020-02-03"}})
            self.assertTrue(any(x['reason']=='FIRST_CLOSE_UNKNOWN' and x['status']=='UNKNOWN' for x in checked))
            self.assertTrue(any(x['reason']=='FIRST_CLOSE_UNKNOWN' for x in issues))
            lookup[('2019-12-31','2020-01-02','CUSIP.H00')]=r.output_row(('2019-12-31','2020-01-02','CUSIP.H00'),[row()])
            rel=r.PILOT+'H/submitted.csv'
            with (root/rel).open(newline='',encoding='utf-8') as f:
                reader=csv.DictReader(f)
                fields=reader.fieldnames
                entries=list(reader)
            entries[0]['order_limit_usd']='100.24'
            csvfile(root/rel,fields,entries)
            issues=[]
            checked=r.compare_pilot(root,lookup,verified,issues,{"2019-12-31":{"execution":"2020-01-02"},"2020-01-31":{"execution":"2020-02-03"}})
            self.assertTrue(any(x['reason']=='LIMIT_MISMATCH' and x['status']=='STOP' for x in checked))
            entries[0]['order_limit_usd']='100.25'
            entries[0]['execution']='2020-01-03'
            csvfile(root/rel,fields,entries)
            fillrel=r.PILOT+'H/fills.csv'
            with (root/fillrel).open(newline='',encoding='utf-8') as f:
                reader=csv.DictReader(f)
                fillfields=reader.fieldnames
                fillrows=list(reader)
            fillrows[0]['execution']='2020-01-03'
            csvfile(root/fillrel,fillfields,fillrows)
            key=('2019-12-31','2020-01-03','CUSIP.H00')
            lookup[key]=r.output_row(key,[row()])
            issues=[]
            checked=r.compare_pilot(root,lookup,verified,issues,{'2019-12-31':{'execution':'2020-01-02'},'2020-01-31':{'execution':'2020-02-03'}})
            self.assertTrue(any(x['reason']=='NOT_FIRST_SESSION' and x['status']=='STOP' for x in checked))
            self.assertEqual(sum(x['status']=='OK' for x in checked),63)


if __name__=='__main__':
    unittest.main(verbosity=2)
