"""Опись раздельных входов контроля E и C. Формирования заявок и учета здесь нет"""
from collections import defaultdict
from copy import deepcopy
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
RAW = HQ/"r25"
PATHS = ("nominal","zero")
STOP = "NOT_GRANTED"
SOURCES = {
    "windows":"inputs/windows.csv", "days":"inputs/sessions.csv",
    "universe":"inputs/universe.csv", "quotes":"results/sol_1/output/marks.csv",
    "prices":"results/terra_a/closes.csv", "deals":"results/terra_a/execution.csv",
    "settlement":"results/terra_b/final/settlements.csv",
    "coverage":"results/terra_b/final/coverage.csv", "events":"results/terra_b/final/events.csv",
}


def need(test, key):
    if not test:
        raise ValueError(key)


def digest(value):
    canonical = json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)
    return sha256(canonical.encode("ascii")).hexdigest()


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def adapters(number):
    name = "ec_r67_"+str(number)
    spec = spec_from_file_location(name,HQ/f"r67/results/sol_{number}/adapter.py")
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pairs(path):
    need(path in PATHS, "path")
    terms = json.loads((HQ/"r61/scenario.json").read_bytes())["rows"]
    source = json.loads((HQ/"r62/inputs/joint_proposals.json").read_bytes())
    need(len(terms)==3 and len(source)==6,"terms")
    items = {}
    for row in source:
        if row["path"]!=path:
            continue
        signal,date,sid = row["key"].split("/")
        premise = row["assumption"]
        need(premise in terms and (signal,date,sid)==tuple(premise[k] for k in ("signal","date","security_id")),
             row["key"])
        need(row["scenario"]==premise["scenario"]=="PLAN_CLOSE_3" and
             row["authorization"]==premise["authorization"]==STOP and date not in items, date)
        edits = {name:part["changes"] for name,part in row["proposals"].items()}
        need(set(edits)==set(row["original"])=={"event","close"},row["key"])
        items[date] = dict(scope="SCENARIO_ONLY",scenario=row["scenario"],signal=signal,date=date,
                           security_id=sid,original=row["original"],changes=edits)
    need(len(items)==3,"dates")
    return items


class Feed:
    """Набор датированных исходных строк, без портфеля и без шага расчета"""
    def __init__(self,path):
        pins = {r["path"]:r["sha256"] for r in read(HQ/"r58/inputs/manifest.csv")}
        self.rows, self.sources = {}, {}
        self.cases = pairs(path)
        for name,relative in SOURCES.items():
            src = RAW/relative
            label = str(src.relative_to(ROOT))
            need(sha256(src.read_bytes()).hexdigest()==pins[label],label)
            self.sources[label] = pins[label]
            by_date = defaultdict(list)
            for row in read(src):
                if name in ("quotes","universe","days","windows"):
                    key = row["signal"]
                elif name=="settlement":
                    key = row["sale_date"]
                else:
                    key = row["date"]
                by_date[key].append(row)
            self.rows[name] = dict(by_date)
        self.windows = []
        self.signals = {}
        for s,entries in self.rows["windows"].items():
            window, = entries
            days = [d["date"] for d in self.rows["days"][s]]
            need((len(days),days[0],days[-1])==(int(window["sessions"]),window["execution"],window["end"]),s)
            self.windows.append(dict(signal=s,days=days))
            self.signals.update(dict.fromkeys(days,s))
        self.days = [day for w in self.windows for day in w["days"]]
        need(len(self.windows)==12 and len(self.signals)==252 and self.days==sorted(self.signals),"calendar")
        need([w["signal"] for w in self.windows]==["2019-12-31"]+[w["days"][-1] for w in self.windows[:-1]]
             and self.days[-1]=="2020-12-30","window limits")
        self.decision = adapters(1).signal_slice
        self.actions = adapters(3).action_slice
        self.prices = adapters(4).price_slice

    def at_signal(self, signal):
        result = self.decision(signal,self.rows["universe"][signal],self.rows["quotes"][signal])
        need(set(result)=={"universe","marks_cents"},(signal,result.get("issues")))
        return deepcopy(result)

    def inputs(self, signal, day):
        need(self.signals.get(day)==signal,(signal,day))
        r = self.rows
        actions = self.actions(signal,day,r["universe"][signal],r["coverage"][day],r["events"].get(day,[]))
        prices = self.prices(signal,day,r["prices"][day],r["deals"].get(day,[]),r["settlement"][day])
        need(set(actions)=={"universe","coverage","events"},(day,actions.get("issues")))
        need(set(prices)=={"closes","execution","settlement"},(day,prices.get("issues")))
        item = self.cases.get(day)
        if item:
            need(item["signal"]==signal and item["original"]["event"] in actions["events"] and
                 item["original"]["close"] in prices["closes"] and
                 not prices["execution"] and not prices["settlement"],day)
        return actions,prices,deepcopy(item)


def describe(path):
    data = Feed(path)
    signals = {}
    sessions = {}
    for window in data.windows:
        signal = window["signal"]
        signals[signal] = digest(data.at_signal(signal))
        for t in window["days"]:
            a,p,c = data.inputs(signal,t)
            sessions[t] = dict(signal=signal,actions=digest(a),prices=digest(p),pair=digest(c) if c else None)
    need(sum(v["pair"] is not None for v in sessions.values())==3,"coverage")
    return dict(status=STOP,sources=data.sources,signals=signals,sessions=sessions,cases=data.cases)


if __name__=="__main__":
    left,right = [describe(p) for p in PATHS]
    need(left==right,"paths")
    with Path(sys.argv[1]).open("x", encoding="utf-8") as out:
        out.write(json.dumps(left,indent=2,sort_keys=True,ensure_ascii=False)+"\n")
    print("MATCH 12 signals, 252 dated inputs, 3 conditional pairs, 0 decisions")
