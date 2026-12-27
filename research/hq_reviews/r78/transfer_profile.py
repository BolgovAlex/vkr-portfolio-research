"""Опись типов. Только поля из закрытого словаря, без значений и внешних зависимостей"""
from pathlib import Path
import csv
import json
import io
import re
import subprocess as sp
import sys

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
BASE = "b212f4b1cd87c72b07c805b5fd9db9b253133f83"
# Термины из постановок и публичных описаний, только в корне объекта
ROOT_KEYS = {
    "forecast": "forecasts forecast signals history boosted_market quantiles scenarios",
    "ranks": "ranks rankings eligible universe baskets signals windows",
    "coverage": "coverage signals windows sessions marks closes events inputs",
    "events": "events terms marks prices execution inputs",
}


def unique(pairs):
    x = dict(pairs)
    if len(x)!=len(pairs):
        raise ValueError
    return x


def invalid(_):
    raise ValueError


def parse(data):
    return json.loads(data,object_pairs_hook=unique,parse_constant=invalid)


def classify(data,domain):
    root = frozenset(ROOT_KEYS[domain].split())
    fields = set()
    def descend(v,k):
        if len(k)>30:
            raise ValueError
        fields.add(("/".join(k),type(v).__name__))
        if isinstance(v,dict):
            for name,val in v.items():
                display = name if len(k)==1 and name in root else "*"
                descend(val,k+(display,))
        elif isinstance(v,list):
            for val in v:
                descend(val,k+("[]",))
    descend(data,("$",))
    return sorted(fields)


def git(*args):
    return sp.check_output(["git",*args],cwd=ROOT,stderr=sp.DEVNULL)


def extract():
    manifest = (HERE/"transfer_sources.csv").read_bytes()
    if git("show",BASE_VERSION+":research/hq_reviews/r78/transfer_sources.csv")!=manifest:
        raise ValueError
    rows=list(csv.DictReader(io.StringIO(manifest.decode("utf-8"),newline="")))
    if len(rows)!=13 or len({r["path"] for r in rows})!=13:
        raise ValueError
    for row in rows:
        path,blob=row["path"],row["blob"]
        if not re.fullmatch("research/mop_dynamic_policy/[a-z_0-9]+/[a-z_]+[.]json",path):
            raise ValueError
        if git("rev-parse",BASE+":"+path).decode().strip()!=blob:
            raise ValueError
    output=[]
    for row in rows:
        data=parse(git("cat-file","blob",row["blob"]))
        for key,kind in classify(data,row['domain']):
            output.append((row["path"],key,kind))
    return output


BASE_VERSION = "a3728b3062e76e71b4d36e2abb53abd3cfdc4c8d"

if __name__=="__main__":
    try:
        table = extract()
        with Path(sys.argv[1]).open("x",encoding="utf-8",newline="") as out:
            w=csv.writer(out,lineterminator="\n")
            w.writerow(["source","field","type"])
            w.writerows(table)
        print("SCHEMA ONLY")
    except Exception:
        raise SystemExit("STOP") from None
