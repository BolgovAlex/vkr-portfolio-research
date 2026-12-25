"""Опись входов R34. На сигнале доступны только остатки и отметки, сделки не создаются"""
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r34.boundary import prepare
from research.hq_reviews.r34.ledger import ROOT, X, Q, LAST, digest, emit, february, index, require, rows

R = X/"r25"
OPEN = "2020-03-02"
KIT = index(rows(HERE/"inputs/kit.csv"),("path",))


def selected(path):
    require(digest((ROOT/path).read_bytes())==KIT[str(path),]["sha256"],path)
    return [r for r in rows(path) if r["signal"]==LAST]


def at_signal(folder):
    marks = index(selected(R/"results/sol_1/output/marks.csv"),("security_id",))
    result = []
    for m in "HBM":
        slot,_,bound = prepare(m,folder)
        def panel(key):
            return index(csv.DictReader(bound.packet.files[key].decode().splitlines()),("security_id",))
        positions,quotes = panel("holdings.csv"),panel("marks.csv")
        require(slot["execution"]==OPEN and positions.keys()==quotes.keys() and
                sum(int(r["active"]) for r in quotes.values())==16,m)
        for k,r in sorted(positions.items()):
            q = quotes[k]
            require(q["signal"]==r["signal"]==LAST and r["model"]==m and q["active"]==marks[k]["active"] and
                    Q(r["mark_usd"])==Q(q["mark_usd"])==Q(marks[k]["mark_usd"])>0,k)
            if q["active"]=="0":
                require(int(r["held_shares"])>0,m,k)
                result.append(dict(model=m,signal=LAST,security_id=k[0],symbol=marks[k]["source_symbol"],
                                shares=r["held_shares"],mark_usd=q["mark_usd"],authorization="NOT_GRANTED"))
    require(len(result)==11 and len({r["security_id"] for r in result})==4,"inactive")
    return result


def sources():
    """Опись источников после решения. Функция собирает документы отдельно от поставщика дня"""
    days = [r["date"] for r in selected(R/"inputs/sessions.csv")]
    data = selected(R/"results/terra_b/final/events.csv")
    require(len(days)==22 and days==sorted(set(days)) and days[0]==OPEN and days[-1]=="2020-03-31","dates")
    require(len(index(data,("date","security_id","event_type")))==10 and all(r["date"] in days for r in data),"events")
    for d in days:
        yield d,february.encode(dict(signal=LAST,date=d,events=[r for r in data if r["date"]==d]))


def build(folder):
    emit(folder/"exits.csv",at_signal(folder))
    emit(folder/"march.csv",[dict(signal=LAST,date=d,events=len(json.loads(data)["events"]),
                                 source_sha256=digest(data),authorization="NOT_GRANTED") for d,data in sources()])
    print("MATCH 11 inactive holdings, 22 March documents, 10 events, 0 trades")


if __name__=="__main__":
    build(Path(sys.argv[1]))
