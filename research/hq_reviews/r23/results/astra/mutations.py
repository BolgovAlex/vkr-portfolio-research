"""Подмены производных таблиц на временных копиях, входы не меняются"""
import csv
import json
from fractions import Fraction as F
from pathlib import Path
import tempfile
import subprocess
import sys


def test(auditor, source, result):
    def read(name):
        with (result/name).open(encoding="utf-8",newline="") as fp:
            return list(csv.DictReader(fp))
    def write(name, rows):
        with (tmp/name).open("w",encoding="utf-8",newline="") as fp:
            writer=csv.DictWriter(fp,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    def run(label,expected):
        p=subprocess.run([sys.executable,"-I","-S","-B",auditor,source,tmp],capture_output=True,text=True)
        record=json.loads(p.stdout)
        if p.returncode!=expected or record["status"]!={0:"PASS",2:"STOP"}[expected]:
            raise RuntimeError([label,p.returncode,record])
        return dict(case=label, code=expected, **record)
    def change(row,key):
        row[key]=str(F(row[key])+F(1,10**12))
    with tempfile.TemporaryDirectory() as work:
        tmp=Path(work)
        for name in ("summary.csv","symbol_summary.csv","fills.csv"):
            write(name,read(name))
        trials=[run("original",0)]
        for label in ("duplicate","missing_case","fee_usd","vwap_usd","coherent_amount"):
            name="fills.csv"
            rows=read(name)
            row=next(x for x in rows if x["status"]=="FULL")
            if label=="duplicate":
                rows[-1]=rows[-2]
            elif label=="missing_case":
                rows.pop()
            elif label=="coherent_amount":
                change(row,"gross_usd")
                row["vwap_usd"]=str(F(row["gross_usd"])/int(row["visible_shares"]))
                row["fee_usd"]=str(F(row["gross_usd"])*F(3,10_000))
            else:
                change(row,label)
            write(name,rows)
            trials.append(run(label,2))
        write(name,read(name))
        for name in ("summary.csv","symbol_summary.csv"):
            for label in ("fill_hi","reject_hi","n_exact_positive","bp_p95","extra_usd_p50","ten_usd_p95","wrong_key"):
                rows=read(name)
                row=next(x for x in rows if x["usd_p50"])
                if label=="wrong_key":
                    rows[-1]=rows[-2]
                elif label=="n_exact_positive":
                    row[label]=str(int(row[label])+1)
                else:
                    change(row,label)
                write(name,rows)
                trials.append(run(name+":"+label,2))
            write(name,read(name))
        return trials


if __name__=="__main__":
    print(json.dumps(test(*map(Path,sys.argv[1:])),indent=2,sort_keys=True))
