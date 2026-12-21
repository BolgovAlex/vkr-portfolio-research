"""Сетка обязательных входов США. Цены, события и позиции портфелей не участвуют в выборе ключей"""
import argparse
import csv
from datetime import date,timedelta
from hashlib import sha256
import json
from pathlib import Path
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
R21 = HERE.parent/"r21"
FIRST,LAST = "2019-12-31","2020-12-30"
CAL = "research/s04_next/daily_calendar.csv"
LOCK = "ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4"


def require(ok,*reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src,strict=True))


def write(path,data):
    with path.open("x",encoding="utf-8",newline="") as dst:
        writer = csv.DictWriter(dst,fieldnames=data[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def timeline(data):
    all_days = [r for r in data if FIRST<=r["date"]<=LAST]
    start = date.fromisoformat(FIRST)
    require([r["date"] for r in all_days]==[(start+timedelta(days=i)).isoformat()
            for i in range((date.fromisoformat(LAST)-start).days+1)],"incomplete calendar")
    require(all(r["xnys_trading_session"] in ("0","1") for r in all_days),"session flag")
    sessions = [r["date"] for r in all_days if r["xnys_trading_session"]=="1"]
    require(len(sessions)==253 and sessions[0]==FIRST and sessions[-1]==LAST,"sessions")
    signals = [x for x,y in zip(sessions,sessions[1:]) if x[:7]!=y[:7]]
    require(len(signals)==12 and signals[0]==FIRST and signals[-1]=="2020-11-30","cuts")
    return sessions,signals


def grid(sessions,signals,forecasts,ranks):
    seen = set()
    windows,universe,calendar = [],[],[]
    for day,end in zip(signals,signals[1:]+[LAST]):
        names = forecasts[day]["ids"]
        require(names==ranks[day]["ids"] and len(set(names))==len(names)==16 and
                all(isinstance(s,str) and s.strip()==s and s for s in names),"ids",day)
        seen.update(names)
        dates = [d for d in sessions if day<d<=end]
        windows.append(dict(signal=day,execution=dates[0],end=end,sessions=len(dates),
                       active=len(names),known=len(seen),daily_keys=len(dates)*len(seen)))
        calendar.extend(dict(signal=day,date=d) for d in dates)
        universe.extend(dict(signal=day,security_id=sid,active=int(sid in names),
                        ordinal=names.index(sid)+1 if sid in names else "") for sid in sorted(seen))
    require([r["date"] for r in calendar]==sessions[1:],"partition")
    return windows,universe,calendar


def prefix(windows,universe,calendar):
    for w in windows[:2]:
        day = w["signal"]
        cut = R21/"market"/day
        expected = [r for r in universe if r["signal"]==day]
        original = rows(cut/"marks.csv")
        keys = [r["security_id"] for r in original]
        require([(r["security_id"],int(r["active"]),w["execution"]) for r in expected]==
                [(r["security_id"],int(r["active"]),r["next_session"]) for r in original],"marks",day)
        order = [r["security_id"] for r in sorted((r for r in expected if r["active"]),key=lambda r:r["ordinal"])]
        require(order==json.loads((cut/"forecast.json").read_text())["ids"],"order",day)
        dates = [r["date"] for r in calendar if r["signal"]==day and r["date"]<="2020-02-03"]
        require([(d,sid) for d in dates for sid in keys]==
                [(r["date"],r["security_id"]) for r in rows(cut/"closes.csv")],"closes",day)


def prepare(out):
    pins = json.loads((R21/"market_inputs.json").read_text())["sha256"]
    require(len(pins)==5,"inputs")
    pins[CAL] = LOCK
    for name,value in pins.items():
        require(digest(ROOT/name)==value,"source",name)
    tapes = [json.loads((ROOT/"research/mop_dynamic_policy"/name/"result.json").read_bytes())["signals"]
             for name in ("nominal_forecast_tape","monthly_rank_tape")]
    windows,universe,calendar = grid(*timeline(rows(ROOT/CAL)),*tapes)
    prefix(windows,universe,calendar)
    out.mkdir()
    for name,data in (("windows",windows),("universe",universe),("sessions",calendar)):
        write(out/(name+".csv"),data)
    paths = sorted([ROOT/n for n in pins]+[R21/"market_inputs.json"])
    sources = [dict(file=f.relative_to(ROOT).as_posix(),sha256=digest(f)) for f in paths]
    write(out/"sources.csv",sources)
    write(out/"kit.csv",[dict(file=f.name,sha256=digest(f)) for f in sorted(out.iterdir())])
    print("PASS input grid",len(windows),"windows",len(calendar),"sessions",len(universe),
          "issue keys",sum(r["daily_keys"] for r in windows),"daily keys")


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        target = args.out or Path(tmp)/"inputs"
        prepare(target)
        if not args.out:
            for file in target.iterdir():
                require(digest(file)==digest(HERE/"inputs"/file.name),"mismatch",file.name)
