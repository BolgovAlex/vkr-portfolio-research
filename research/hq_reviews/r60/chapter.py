"""Сопоставление завершенных участков. Входы только из сохраненных таблиц"""
from collections import defaultdict
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import c, u
from figure import render

BASE = 100_000_000_000
PREFIX = c.HQ/"r57/inputs"
THIRD = c.HERE/"record"


def verify():
    c.pins("control", "calendar")
    pins = {r["path"]:r["sha256"] for r in c.read(c.HERE/"inputs/manifest.csv")}
    for name in ("daily.csv", "rights.csv"):
        f = PREFIX/name
        c.require(c.digest(f) == pins[str(f.relative_to(c.ROOT))], "INPUT", name)
    for line in (c.HERE/"inputs/handoff.sha256").read_text().splitlines():
        sha, name = line.split()
        if "/record/" in name:
            c.require(c.digest(c.ROOT/name) == sha, name)


def money(value):
    scaled = Fraction(value) * 1000000
    c.require(scaled.denominator == 1, "UNITS", value)
    return int(scaled)


def flows(model):
    buys, sells, fees, rights = (defaultdict(int) for _ in range(4))
    def fill(day, value, cost):
        c.require(abs(value)*3 == cost*10000, model,day,"COMMISSION")
        (buys if value > 0 else sells)[day] += abs(value)
        fees[day] += cost
    for r in c.read(u.R25/f"pilot/nominal/{model}/fills.csv"):
        c.require(r["model"] == model, "BOOK")
        fill(r["execution"],int(r["archived_fill"])*money(r["fill_price_usd"]),money(r["commission_usd"]))
    for r in c.read(THIRD/"fills.csv"):
        if r["model"] == model:
            fill(r["date"],int(r["fill"])*int(r["close_cents"])*10000,int(r["fee_micro"]))
    for r in c.read(PREFIX/"rights.csv"):
        if r["model"] == model:
            rights[r["ex"]] += int(r["grant_micro"])
    for r in c.read(THIRD/"events.csv"):
        if r["model"] == model and r["action"] == "EARN":
            rights[r["date"]] += int(r["amount_micro"])
    return buys, sells, fees, rights


def series(model, days):
    before = [r for r in c.read(PREFIX/"daily.csv") if r["model"] == model and r["fee_bp"] == "3"]
    after = [r for r in c.read(THIRD/"daily.csv") if r["model"] == model]
    rows = before+after
    c.require([r["date"] for r in rows] == days and len(before) == 41 and len(after) == 22, "DATES")
    nav = [int(r["nav_micro"]) for r in rows]
    equity = [int(r["equity_micro"]) for r in rows]
    c.require(nav[0] == BASE and equity[0] == 0, "START")
    for t, r in enumerate(c.read(u.R25/f"pilot/nominal/{model}/daily.csv")):
        c.require(r["date"] == days[t] and money(r["archive_nav_usd"]) == nav[t], model, days[t], "PILOT")
    buys, sells, fees, earned = flows(model)
    for items in (buys,sells,fees,earned):
        c.require(set(items) <= set(days[1:]), "OUT_OF_SCOPE")
    table = []
    for j,r in enumerate(rows):
        day = days[j]
        pending = int(r["pending_micro"] if j < len(before) else r["unsettled_micro"])
        c.require(nav[j] == equity[j]+int(r["cash_micro"])+pending+int(r["rights_micro"]), model,day,"NAV")
        price = equity[j]-equity[j-1]-buys[day]+sells[day] if j else 0
        if j:
            c.require(nav[j]-nav[j-1] == price+earned[day]-fees[day], model,day,"ATTRIBUTION")
        if j >= len(before):
            c.require(price == int(r["price_micro"]) and earned[day] == int(r["earned_micro"])
                      and fees[day] == int(r["cost_micro"]), day,"MARCH")
        table.append(dict(model=model,date=day,nav=nav[j],equity=equity[j],price=price,
                          earned=earned[day],fee=fees[day],buy=buys[day],sell=sells[day]))
    return table


def fmt(n):
    return format(n, ".8f")


def report(table):
    initial, final = table[0]["nav"], table[-1]["nav"]
    model = table[0]["model"]
    peak = trough = top = table[0]
    depth = Fraction(0)
    for row in table[1:]:
        if row["nav"] > top["nav"]:
            top = row
        current = 1-Fraction(row["nav"],top["nav"])
        if current > depth:
            peak,trough,depth = top,row,current
    values = {k:sum(r[k] for r in table[1:]) for k in ("price","earned","fee","buy","sell")}
    mean = sum(D(r["equity"])/r["nav"] for r in table[1:])/(len(table)-1)
    return dict(model=model,start=table[0]["date"],end=table[-1]["date"],sessions=len(table)-1,
                start_micro=initial,end_micro=final,simple_pct=fmt(100*(D(final)/initial-1)),
                log_bp=10000*(D(final)/initial).ln(),peak=peak["date"],bottom=trough["date"],
                drawdown_pct=fmt(100*D(depth.numerator)/depth.denominator),
                mean_equity_pct=fmt(100*mean),gross_turnover_pct=fmt(100*D(values["buy"]+values["sell"])/BASE),
                **{k+"_micro":v for k,v in values.items()})


def pairs(summary):
    models = {r["model"]:r for r in summary}
    for l,r in ("BH","HM","BM"):
        first, second = models[l],models[r]
        terms = {k:first[k]-second[k] for k in ("price_micro","earned_micro","fee_micro")}
        gap = first["end_micro"]-second["end_micro"]
        delta = gap-(first["start_micro"]-second["start_micro"])
        c.require(delta == terms["price_micro"]+terms["earned_micro"]-terms["fee_micro"],"PAIR")
        yield dict(pair=l+"-"+r,start=first["start"],end=first["end"],change_gap_micro=delta,
                   end_gap_micro=gap,log_gap_bp=first["log_bp"]-second["log_bp"],**terms)


def publish(folder):
    verify()
    windows = list(c.calendar().values())[:3]
    days = ["2019-12-31"]+[d for dates,_ in windows for d in dates]
    daily = [series(m,days) for m in c.MODELS]
    ends = [0]+[days.index(dates[-1]) for dates,_ in windows]
    c.require(ends == [0,21,40,62], "CALENDAR")
    summaries, contrasts = [], []
    for i,j in [*zip(ends,ends[1:]), (0,ends[-1])]:
        group = [report(t[i:j+1]) for t in daily]
        comp = list(pairs(group))
        c.require(abs(comp[0]["log_gap_bp"]+comp[1]["log_gap_bp"]-comp[2]["log_gap_bp"]) < D("1e-40"), "PAIRS")
        summaries.extend(group)
        contrasts.extend(comp)
    for k in range(3):
        diff = [D(t["log_gap_bp"]) for t in contrasts[k::3]]
        c.require(abs(sum(diff[:3])-diff[-1]) < D("1e-40"),"LOG_SUM")
    for group, field in ((summaries, "log_bp"), (contrasts, "log_gap_bp")):
        for row in group:
            row[field] = fmt(row[field])
    folder.mkdir()
    for name,rows in (("quarter",summaries),("pairs",contrasts),("daily",[r for t in daily for r in t])):
        with (folder/(name+".csv")).open("w",encoding="utf-8",newline="") as stream:
            out = csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
            out.writeheader()
            out.writerows(rows)
    (folder/"comparison.svg").write_bytes(render(daily).encode())
    print("MATCH 3 accounts, 62 transitions per account, 12 summaries, 12 paired contrasts")


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 48
        publish(Path(sys.argv[1]))
