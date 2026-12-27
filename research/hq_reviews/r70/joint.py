"""Сверка разложения роста, границ оборота и входов контроля без торговых решений"""
from csv import DictReader, DictWriter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROLES = HQ/"r69/results"
DATA = HQ/"r68/shared"
PAIRS = ("B-M","B-H","H-M")


def need(ok,key):
    if not ok:
        raise ValueError(key)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(DictReader(src))


def write(rows,dest):
    with dest.open("x", encoding="utf-8", newline="") as out:
        wr = DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        wr.writeheader()
        wr.writerows(rows)


def result(who,name):
    return read(ROLES/who/"output"/(name+".csv"))


def dec(q):
    return D(q.numerator)/q.denominator if isinstance(q,Q) else D(q)


def fmt(q):
    return format(dec(q),".12f")


def module(path):
    name = "joint_"+path.parent.name+"_"+path.stem
    spec = spec_from_file_location(name,path)
    mod = module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def input_checks():
    # Только исходный срез без количества. Не вызывать prepare или drive на рыночной ленте
    feed = module(HQ/"r69/feed.py")
    pins = json.loads((HQ/"r69/slices.json").read_bytes())
    actions = module(ROLES/"sol_3/adapter.py")
    quotes = module(ROLES/"sol_4/adapter.py")
    checks = []
    for path in feed.PATHS:
        data = feed.Feed(path)
        for t,case in sorted(data.cases.items()):
            left,right,pair = data.inputs(case["signal"],t)
            signed = pins["sessions"][t]
            need(pair==case==pins["cases"][t] and feed.digest(pair)==signed["pair"],(path,t))
            for which,source,api in (("actions",left,actions),("prices",right,quotes)):
                need(feed.digest(source)==signed[which],(t,which))
                ok = api.validate(source,pair)
                need(ok=={"status":"OK"},(path,t,which,ok))
                need(feed.digest(source)==signed[which] and feed.digest(pair)==signed["pair"],(t,"mutation"))
                checks.append(dict(path=path,date=t,security_id=case["security_id"],side=which,
                                   input_hash=signed[which],validation=ok["status"],authorization="NOT_GRANTED"))
    need(len(checks)==12,"checks")
    return checks
