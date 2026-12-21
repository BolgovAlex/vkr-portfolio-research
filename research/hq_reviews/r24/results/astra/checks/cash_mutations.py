"""Подмены денежных результатов и свидетелей в изолированных копиях"""
import csv
import json
from fractions import Fraction as F
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def mutate(program, source, output):
    mutations = [
        ("controls", "duplicate"), ("controls", "missing"), ("controls", "gross_usd"),
        ("controls", "fee_usd"), ("control_accounts", "nav_usd"),
        ("witnesses", "missing"), ("witnesses", "capacity"), ("witnesses", "at_close"),
        ("witnesses", "tail_price_usd"), ("accounts", "missing"),
        ("accounts", "pending_to_cash"), ("accounts", "return_bp"),
        ("bounds", "common_lo_bp"), ("bounds", "common_hi_bp"), ("bounds", "archive_bp")
    ]
    reports=[]
    with tempfile.TemporaryDirectory() as work:
        out = Path(work)
        for name in sorted({table for table,field in mutations}):
            shutil.copyfile(output/(name+".csv"), out/(name+".csv"))

        def call(label, code):
            cmd = [sys.executable, "-I", "-B", program, source, out]
            p = subprocess.run(cmd, capture_output=True, text=True)
            data = json.loads(p.stdout)
            if p.returncode != code or data["status"] != ("STOP" if code else "PASS"):
                raise RuntimeError((label, p.returncode, data))
            reports.append(dict(case=label, exit_code=code, **data))

        call("original",0)
        for table,field in mutations:
            target = out/(table+".csv")
            with target.open(encoding="utf-8",newline="") as stream:
                data = list(csv.DictReader(stream))
            if field == "duplicate":
                data.append(data[-1])
            elif field == "missing":
                data.pop()
            elif field in ("at_close","capacity"):
                row = data[0]
                row[field] = str(int(row["capacity"])+1)
            elif field == "pending_to_cash":
                row = next(r for r in data if F(r["pending_usd"]) > 0)
                row["cash_usd"] = str(F(row["cash_usd"])+F(row["pending_usd"]))
                row["pending_usd"] = "0"
            else:
                data[0][field] = str(F(data[0][field])+F(1,10**12))
            with target.open("w",encoding="utf-8",newline="") as stream:
                writer = csv.DictWriter(stream,fieldnames=data[0].keys(),lineterminator="\n")
                writer.writeheader()
                writer.writerows(data)
            call(table+"."+field,2)
            shutil.copyfile(output/target.name,target)
    return reports


if __name__=="__main__":
    print(json.dumps(mutate(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
