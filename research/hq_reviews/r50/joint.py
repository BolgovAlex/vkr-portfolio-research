"""Совместный проход R49 на искусственных входах с переносом состояния через JSON"""
from fractions import Fraction as F
import importlib.util
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from timing import CALENDARS, HERE, INPUT, MODELS, SCOPE, compare, reference, require, save, sources


def component(role):
    name = "r49_"+role
    path = INPUT.parent/"results"/role/"run.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


def encoded(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",",":"))


def call(fn, *args):
    initial = encoded(args)
    out = fn(*args)
    require(initial == encoded(args) and out["scope"] == SCOPE, fn.__name__, "inputs or scope")
    return json.loads(encoded(out))


def lower_bound(a, values, fixed):
    """Для двух необходимых неравенств достаточно концов и точек смены знака в сумме модулей"""
    b, c = (i for i in MODELS if i != a)
    nav = {m: fixed[m]+sum(values[m].values()) for m in MODELS}
    ids = set().union(*(values[m] for m in MODELS))
    diffs = [(values[a].get(s,0)-values[b].get(s,0), values[a].get(s,0)-values[c].get(s,0))
             for s in ids]
    weights = {F(0),F(1)}
    weights.update(F(y, y-x) for x,y in diffs if x*y < 0)
    bound = F(0)
    for w in weights:
        need = w*nav[b]+(1-w)*nav[c]-nav[a]
        if need > 0:
            power = sum(abs(w*x + (1-w)*y) for x,y in diffs)
            if power < need:
                return None
            bound = max(bound, need/power)
    return bound


def certificate(out, values, fixed):
    require(set(out["by_model"]) == set(MODELS), "leaders")
    result = {}
    for m, proof in out["by_model"].items():
        threshold = lower_bound(m,values,fixed)
        if threshold is None:
            require(proof["status"] == "IMPOSSIBLE" and proof["radius"] is None and
                    not proof["shifts"], m, "bound")
            result[m] = "IMPOSSIBLE"
            continue
        r = F(proof["radius"])
        shifts = {s:F(v) for s,v in proof["shifts"].items()}
        ids = set().union(*(values[k] for k in MODELS))
        require(proof["status"] == "ATTAINED" and r == threshold and set(shifts) <= ids and
                all(abs(x) <= r for x in shifts.values()), m, "radius")
        marked = {k:fixed[k]+sum(v*(1+shifts.get(s,0)) for s,v in values[k].items()) for k in MODELS}
        require(marked[m] == max(marked.values()), m, "witness")
        result[m] = str(r)
    return result


def rights_map(rows):
    items = {(r["sid"],r["origin"]):(r["amount"],r["due"]) for r in rows}
    require(len(items) == len(rows), "duplicate right")
    return items


def strict(source, dividends, seed):
    def no_tape(*args):
        raise AssertionError("STRICT accessed prices")
    gate = source.market(seed, "MARK", 0, no_tape, "STRICT")
    require((gate["status"],gate["reason"],gate["reads"]) == ("STOP","FE_NONSESSION",0), "strict")
    for m,book in seed["books"].items():
        held = {s:r["held"] for s,r in book["positions"].items()}
        result = dividends.rights(book, book["rights"], held, None, "STRICT")
        require(result["status"] == "STOP" and result["reason"] == "FE_NONSESSION", "strict", m)
    print("MATCH STRICT blocks all books before tape")


def run(dest):
    seed, tape, examples = sources()
    expected = reference(seed,tape,examples)
    stock, money, dividends, source, math = map(component, ("sol_1","sol_2","sol_3","sol_4","astra"))
    strict(source,dividends,seed)
    require(seed == sources()[0], "strict changed seed")
    results, leaders, states = {}, [], []
    for case, days in sorted(tape.items()):
        held = {m:{s:r["held"] for s,r in b["positions"].items()} for m,b in seed["books"].items()}
        opened = {m:b["rights"] for m,b in seed["books"].items()}
        balances = {}
        for t, frame in enumerate(days):
            reads = []
            def load_day(name,index):
                require((name,index) == (case,t) and not reads, "future or duplicate read")
                reads.append((name,index))
                return json.loads(encoded(frame))
            before = encoded(seed)
            feed = source.market(seed,case,t,load_day,"NEXT_CLOSE")
            require(before == encoded(seed) and feed["scope"] == SCOPE and feed["status"] == "OK"
                    and feed["reads"] == len(reads) == 1 and feed["day"] == frame and
                    set(feed["deals"]) == set(MODELS), case,t,"source")
            values, fixed = {}, {}
            for m, book in seed["books"].items():
                e = examples[case][m]
                deal = feed["deals"][m]
                require(deal["fills"] == (e["fills"] if t == 0 else {}) and
                        all(deal[k] == (e[k] if t == 0 else 0) for k in ("fees","debit","proceeds")),
                        m,t,case,"deal")
                r = call(dividends.rights,book,opened[m],held[m],feed["day"],"NEXT_CLOSE")
                claims = rights_map(opened[m])
                new = {}
                for s, event in frame["ex"].items():
                    n = held[m][s] if s in held[m] else book["outside_zero"][s]
                    new[s,event["origin"]] = n*event["rate"], event["due"]
                claims.update(new)
                paid = {k:v for k,v in claims.items() if v[1]==t}
                remain = {k:v for k,v in claims.items() if v[1]!=t}
                require(r["status"] == "OK" and new == rights_map(r["created"]) and
                        paid == rights_map(r["paid"]) and remain == rights_map(r["opened"])
                        and r["grant"] == e["grant"][t] and r["pay"] == e["pay"][t], case,m,t,"rights")
                opened[m] = r["opened"]
                pos = call(stock.inventory,book,held[m],feed["day"],deal["fills"])
                marks = {s:n*frame["marks"][s]*10000 if n else 0 for s,n in e["after"].items()}
                exits = sorted(s for s,n in e["after"].items() if n and book["positions"][s]["exit"])
                require(pos["after"] == e["after"] and pos["value"] == marks and
                        pos["failed_exit"] == exits and pos["equity"] == sum(marks.values()), case,m,t,"stock")
                held[m] = pos["after"]
                values[m] = pos["value"]
                for name in CALENDARS:
                    sd = seed["settlement_days"][name]
                    row = call(money.ledger, book, balances.get((name,m)), t, sd,
                               deal, pos["equity"], r["grant"], r["pay"])
                    key = case, name, m, t
                    ref = expected[key]
                    require(all(row[k] == n for k,n in ref.items()) and row["t"] == t and
                            row["release_day"] == (max(sd)+1 if ref["pending"] else None), *key,"ledger")
                    other = row["cash"]+row["pending"]+row["rights"]
                    require(fixed.setdefault(m,other) == other and row["nav"] == other+pos["equity"], *key)
                    balances[name,m] = row
                    results[key] = row
                    states.append(dict(case=case,calendar=name,model=m,t=t,open_count=len(remain),
                                       failed_exits=len(exits),**{k+"_micro":row[k] for k in ref},scope=SCOPE))
            radius = certificate(call(math.lead, values, fixed), values, fixed)
            for m in MODELS:
                leaders.append(dict(case=case, t=t, model=m, radius=radius[m], scope=SCOPE))
    cross, clocks = compare(results)
    dest.mkdir()
    save(dest/"next_open.csv",cross)
    save(dest/"settlement.csv",clocks)
    save(dest/"states.csv",states)
    save(dest/"leaders.csv",leaders)
    print("MATCH 25 common test days, 75 inventories and rights queues, 150 balances, 75 leadership bounds")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
