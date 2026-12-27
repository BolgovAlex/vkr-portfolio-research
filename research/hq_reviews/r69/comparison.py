"""Совместное сравнение стратегий на завершенном периоде разработки США"""
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"r68"
ROLES = BASE/"results"
SHARED = BASE/"shared"
ANNUAL = BASE.parent/"r67/year3/record/record"
MODELS = "HBM"
PAIRS = ("BM", "BH", "HM")


def need(test, key):
    if not test:
        raise ValueError(key)


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write(rows, path):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def decimal(value):
    return D(value.numerator)/value.denominator if isinstance(value, Q) else D(value)


def fmt(value):
    return format(decimal(value),".12f")


def collect():
    original = json.loads((ANNUAL/"measures.json").read_bytes())
    account_rows = read(SHARED/"accounts.csv")
    dates = sorted({r["date"] for r in account_rows})
    need(len(dates)==253 and (dates[0],dates[-1])==("2019-12-31","2020-12-30"),"dates")
    need(original["status"]=="OK" and original["last_common"]==dates[-1],"archive")
    month_end = [t for t,next_t in zip(dates, dates[1:]+[""]) if next_t[:7]!=t[:7]]
    executions = sorted({r["execution"] for r in read(SHARED/"batches.csv")})
    need(len(executions)==12 and len(month_end)==13 and all(
        a<t<b for a,t,b in zip(month_end,executions,month_end[1:])),"calendar")
    accounts = {}
    need(len(account_rows)==759,"length")
    for model in MODELS:
        ref = original["accounts"][model]
        data = [v for v in account_rows if v["model"]==model]
        need([v["date"] for v in data]==dates==[v["date"] for v in ref["daily"]],model)
        nav = {r["date"]:int(r["nav_micro"]) for r in data}
        need(nav[dates[0]]==100000000000 and min(nav.values())>0,model)
        turnover = Q()
        for row, check in zip(data,ref["daily"]):
            t = row["date"]
            need(nav[t]==check["nav_micro"] and nav[t]==sum(int(row[f+"_micro"])
                 for f in ("cash","pending","rights","stock")),(model,t,"account"))
            if t==dates[0]:
                continue
            cost = int(row["cost_micro"])
            gross = check["buy_micro"]+check["sell_micro"]
            need(gross==int(row["turnover_micro"]) and cost*10000==gross*3,(model,t,"fees"))
            need(t in executions or not gross,(model,t,"batch"))
            turnover += Q(gross,nav[t]+cost)
        need(ref["price_micro"]+ref["earned_micro"]-ref["commission_micro"]==
             nav[dates[-1]]-nav[dates[0]]==ref["change_micro"],model)
        accounts[model] = dict(nav=nav,turnover=turnover,drawdown=Q(ref["drawdown"]),
                               price=ref["price_micro"],rights=ref["earned_micro"],
                               fees=ref["commission_micro"],traded=ref["gross_turnover_micro"])
    return accounts, month_end, executions


def split(accounts, dates, executions):
    # Оба календаря начинаются и заканчиваются на одних и тех же оценках счета
    pieces, contrasts = [], {}
    for pair in PAIRS:
        a,b = (accounts[m] for m in pair)
        def growth(t0,t1):
            ratio = Q(a["nav"][t1]*b["nav"][t0],a["nav"][t0]*b["nav"][t1])
            return decimal(ratio).ln()*10000
        full = growth(dates[0],dates[-1])
        mid = growth(executions[0],executions[-1])
        edge = full-mid
        for calendar, grid in (("execution",[dates[0],*executions,dates[-1]]),("calendar",dates)):
            values = []
            for n,(s,t) in enumerate(zip(grid,grid[1:])):
                phase = "period"
                if calendar=="execution" and n in (0,12):
                    phase = "initial" if not n else "final"
                effect = growth(s,t)
                values.append(effect)
                pieces.append(dict(pair=pair,calendar=calendar,phase=phase,start=s,end=t,log_bp=fmt(effect)))
            need(abs(sum(values)-full)<D("1e-40"),(pair,calendar,"growth"))
            if calendar=="execution":
                need(abs(values[0]+values[-1]-edge)<D("1e-40"),(pair,"edges"))
        diff = {k:a[k]-b[k] for k in ("price","rights","fees","traded","turnover","drawdown")}
        diff["capital"] = a["nav"][dates[-1]]-b["nav"][dates[-1]]
        need(diff["capital"]==diff["price"]+diff["rights"]-diff["fees"],pair)
        diff.update(full=full,edge=edge,mid=mid)
        contrasts[pair] = diff
    for field in contrasts["BM"]:
        gap = contrasts["BM"][field]-contrasts["BH"][field]-contrasts["HM"][field]
        need(abs(gap)<D("1e-40"),("contrast",field))
    return pieces,contrasts
