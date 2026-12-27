"""Опись запуска, неизменность источников и тождественная шкала цен"""
from collections import Counter
from fractions import Fraction
import json
import sys

from frames_common import HQ, HERE, b, g, require, pair, pair_key, service, checked
from frames import read
sys.path.insert(0,str(HQ/"r75/m04_runtime"))
from sequence import CALENDAR, calendar

GOLD = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"
ROOT = HQ.parents[1]
SOURCES = ("inputs/sessions.csv","inputs/universe.csv","inputs/windows.csv",
           "results/astra/forecasts.csv","results/astra/intervals.csv",
           "results/sol_1/output/marks.csv","results/terra_a/closes.csv",
           "results/terra_a/execution.csv","results/terra_b/final/coverage.csv",
           "results/terra_b/final/events.csv","results/terra_b/final/settlements.csv")


def rel(f):
    return str(f.relative_to(ROOT))


def controls():
    git = g.probe.git
    path = HQ/"r58/inputs/manifest.csv"
    require(g.digest(path)==b.c.MANIFEST,"INPUT_VERSION")
    inputs = {r["path"]:r for r in b.c.read(path)}
    active = {rel(HQ/"r25"/name):inputs[rel(HQ/"r25"/name)] for name in SOURCES}
    require(len(active)==11,"ORIGINAL_SOURCES")
    for n,r in active.items():
        require(git("rev-parse","HEAD:"+n)==r["blob"]==git("rev-parse",GOLD+":"+n),
                "INPUT_BLOB/"+n)
    for sub in ("r58/common.py","r58/results","r59/interfaces.py","r59/kit.py","r59/results",
                "r60/bridge.py","r60/results/sol_2/adapter.py","r61/joint.py","r61/join_cases.py",
                "r61/probe.py","r61/results/sol_3/adapter.py","r61/results/sol_4/adapter.py",
                "r61/scenario.json","r62/paired.py","r66/results/astra","r67/year3/program.json",
                "r67/year3/annual_runtime/order_gate.py","r60/references/ENV.json"):
        n = rel(HQ/sub)
        require(git("rev-parse","HEAD:"+n)==git("rev-parse",GOLD+":"+n),"BACKBONE/"+sub)
    require(g.DECISION.bridge_module() is b and b.c.FEE==3,"LEGACY_BINDING")
    for book in "HBM":
        g.lock_program(book)
    return active


def identity_projection():
    project = service("r74","sol_4")
    totals,seen = Counter(),set()
    known = {}
    factors = {(r["regime"],r["date"]):r["scale"] for r in read("r71/factors/scale.csv")}
    require(len(factors)==759,"FACTOR_GRID")
    for r in read("r72/prices/prices.csv"):
        key = pair_key(r)
        require(key not in seen,"DUPLICATE_PRICE")
        seen.add(key)
        phase,signal,day,sid=key
        totals[phase,r["status"]] += 1
        if phase=="conditional_close":
            require(r["status"]=="SCENARIO_ONLY","SPECIAL")
            for mode in ("0","1","2"):
                require(round(Fraction(factors[mode,day])*int(r["source_cents"]))==
                        int(r["m"+mode+"_cents"]),"CONDITIONAL")
            continue
        nominal = int(r["source_cents"]) if r["status"]=="OK" else None
        answer = checked(project, dict(op="project", signal=signal,date=day,security_id=sid,
            phase=phase,regime="source",scale="1",row=r,nominal_cents=nominal),r["status"])
        if nominal is not None:
            require(answer["cents"]==nominal==answer["nominal_cents"],"UNIT_SCALE")
            if (day,sid) in known:
                require(known[day,sid]==nominal,"BOUNDARY")
            known[day,sid] = nominal
    counts = {"/".join(k):v for k,v in sorted(totals.items())}
    require(counts=={"close/OK":10276,"close/UNKNOWN":43,"execution/OK":489,
                     "execution/UNKNOWN":1,"signal/OK":489,"signal/UNKNOWN":1,
                     "conditional_close/SCENARIO_ONLY":3},"PRICE_COVERAGE")
    return counts


def files():
    lock = HERE/"lock.sha256"
    pairs = [s.split("  ",1) for s in lock.read_text().splitlines()]
    require(len({k for _,k in pairs})==len(pairs)>0,"CODE_MANIFEST")
    for expected,k in pairs:
        file = ROOT/k
        require(file.is_file() and file.resolve()==file and ROOT in file.parents
                and g.digest(file)==expected,"VERSION/"+k)
    return len(pairs)


def static():
    require(g.probe.ROOT==ROOT and b.u.R25==HQ/"r25","REPOSITORY")
    require(len(calendar(CALENDAR.read_bytes()))==126,"SCHEDULE")
    require(len(pair.assumptions())==3,"PAIRS")
    report = dict(sources=len(controls()), modes=3, identity=identity_projection(),
                  expected_slots=126, commands_started=0)
    return report


def verify():
    static()
    files()
    g.probe.environment()
    # Только в опубликованном допуске к запуску, без чтения архивов
    for name,row in controls().items():
        f = ROOT/name
        require(f.resolve()==f and g.digest(f)==row["sha256"],"SOURCE_BYTES/"+name)


if __name__=="__main__":
    print(json.dumps(static(),sort_keys=True))
