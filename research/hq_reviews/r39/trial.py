"""Подготовить общий проверочный пакет. Цели моделей в тест не входят"""
import csv
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
path = here.parent/"r38/results/sol_1/output/issues.csv"
with path.open(newline="") as src:
    rows = [r for r in csv.DictReader(src) if r["case"]=="BEFORE"]
keys = [(r["model"],r["security_id"]) for r in rows]
if len(set(keys))!=len(keys) or len(keys)!=59 or any(r["active"] not in ("True","False") for r in rows):
    raise ValueError("unexpected control population")
writer = csv.writer(sys.stdout,lineterminator="\n")
writer.writerow(("model","signal","security_id","cash_limited_signed"))
for r in rows:
    held = int(r["shares"])
    change = -held if r["active"]=="False" else (1 if held==0 else 0)
    writer.writerow((r["model"],r["signal"],r["security_id"],change))
