"""Совместная сверка R71 на искусственных входах и календарных ключах"""
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction as F
import csv
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r71"
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
MODELS = "HBM"
MASS = (F(1, 9), F(4, 9), F(4, 9))


def need(ok, *msg):
    if not ok:
        raise ValueError(msg)


def module(role):
    base = OLD / "results" / role
    spec = importlib.util.spec_from_file_location("r71_" + role, base / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    example = json.loads((base / "output/example.json").read_bytes())
    original = deepcopy(example["request"])
    response = mod.process(example["request"])
    need(example["response"] == response and example["request"] == original, "example", role)
    return mod.process


def call(services, role, op, expected="OK", **kwargs):
    request = dict(op=op, **kwargs)
    original = deepcopy(request)
    answer = services[role](request)
    need(request == original, "mutation", role)
    need(json.loads(json.dumps(answer, allow_nan=False)) == answer, "json", role)
    need(answer["status"] == expected, role, expected, answer.get("reason", ""))
    if expected != "OK":
        need(answer.get("reason"), "reason", role)
    return answer


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def save(out, name, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def quote(services, j, day, phase, scale, c):
    target = round(F(scale) * c)
    args = dict(date=day, phase=phase, regime=j, scale=scale, cents=c)
    r = call(services, "sol_4", "price", **args)
    need(r["cents"] == target and F(r["shift_bp"]) == F(10000 * (target - c), c), day, j)
    return target


def prices(services):
    data = defaultdict(list)
    for r in read(OLD / "factors/scale.csv"):
        data[int(r["regime"])].append(dict(date=r["date"], t=int(r["t"]), scale=r["scale"],
            signal=int(r["signal"]), next_close=int(r["next_close"])))
    need(set(data) == {0, 1, 2}, "paths")
    result = []
    x, y = "SYNTHETIC.X", "SYNTHETIC.Y"
    for j, timeline in data.items():
        need(len(timeline) == 253, j)
        for t, entry in enumerate(timeline):
            day = entry["date"]
            a = call(services, "sol_2", "slice", through=day, regime=j, timeline=timeline[:t+1])
            need(all(a[k] == entry[k] for k in entry), "slice", day)
            scale = a["scale"]
            cents = quote(services, j, day, "close", scale, 12345)
            stock = ""
            if entry["next_close"]:
                need(quote(services, j, day, "execution", scale, 12345) == cents, "execution")
            if entry["signal"]:
                need(quote(services, j, day, "signal", scale, 12345) == cents, "mark")
                yy = quote(services, j, day, "signal", scale, 895)
                for m in MODELS:
                    b = call(services, "sol_1", "signal", regime=j, model=m, signal=day,
                             ids=[x], held={x: 4, y: 3}, marks_cents={x: cents, y: yy}, scale=scale)
                    stock = (4 * cents + 3 * yy) * 10000
                    need(b["active"] == [x] and b["exits"] == [y] and b["stock_micro"] == stock
                         and b["marks_cents"] == {x: cents, y: yy}, day, m)
            result.append(dict(regime=j, **entry, synthetic_cents=cents, synthetic_stock_micro=stock))
        call(services, "sol_2", "slice", "STOP", through=timeline[-2]["date"], regime=j, timeline=timeline)
        call(services, "sol_1", "signal", "UNKNOWN", regime=j, model="H", signal=timeline[0]["date"],
             ids=[x], held={y: 1}, marks_cents={x: 12345, y: None}, scale="1")
        call(services, "sol_4", "price", "STOP", date=timeline[0]["date"], phase="close",
             regime=j, scale="1/2", cents=1)
    return result


def events(services):
    result = []
    for j in range(3):
        for q in (0, 3, 5):
            for cash in (0, 180000, None):
                t = "2001-01-03"
                e = dict(security_id="SYNTHETIC.X", scheduled="2001-02-02", quantity_before=q,
                         cash_per_share_micro=cash)
                status = "UNKNOWN" if q > 0 and cash is None else "OK"
                r = call(services, "sol_3", "rights", status, date=t, regime=j, events=[e])
                if status == "OK":
                    need(r["claims"] == ([] if not q else [dict(security_id=e["security_id"],
                         origin=t, planned=e["scheduled"], amount_micro=q*cash)]), "claim")
                result.append(dict(regime=j, quantity=q, cash_per_share_micro=cash, status=status,
                                   amount_micro=q * (cash or 0) if status == "OK" else ""))
    return result


def risk(services):
    # Искусственные потери. У каждой книги свой худший режим
    losses = dict(H=(30000, 10000, -5000), B=(-1000, 25000, 20000), M=(15000, -2000, 27000))
    report = []
    for mask in range(512):
        cases, by = [], {}
        for i, m in enumerate(MODELS):
            miss = []
            for j in range(3):
                hidden = bool(mask & (1 << (3 * i + j)))
                if hidden:
                    miss.append(j)
                value = None if hidden else (100000 - losses[m][j]) * 1000000
                cases.append(dict(model=m, regime=j, terminal_micro=value))
            by[m] = miss
        ans = call(services, "astra", "risk", "UNKNOWN" if mask else "OK", outcomes=cases)
        tails = {}
        for m in MODELS:
            b = ans["books"][m]
            u = sum((MASS[j] for j in by[m]), F(0))
            need(F(b["unknown_mass"]) == u, m, mask, "mass")
            tails[m] = None if u else max(losses[m]) * 1000000
            need(b["var95_micro"] == b["es95_micro"] == tails[m], m, mask, "tail")
            for limit, tag in ((10000, "p10"), (25000, "p25")):
                low = sum((mass for j, mass in enumerate(MASS)
                           if j not in by[m] and losses[m][j] > limit), F(0))
                need(list(map(F, b[tag])) == [low, low + u], m, mask, tag)
            if mask in (0, 1, 7, 511):
                report.append(dict(mask=mask, model=m, unknown_mass=u, var95_micro=b["var95_micro"],
                    es95_micro=b["es95_micro"], p10_low=b["p10"][0], p10_high=b["p10"][1],
                    p25_low=b["p25"][0], p25_high=b["p25"][1]))
        for tag in ("B-M", "B-H", "H-M"):
            x, y = tag.split("-")
            expected = None if by[x] or by[y] else tails[x] - tails[y]
            p = ans["pairs"][tag]
            need(p["delta_var95_micro"] == p["delta_es95_micro"] == expected, tag, mask)
    return report


if __name__ == "__main__":
    services = {role: module(role) for role in ROLES}
    calendar = prices(services)
    claims = events(services)
    bounds = risk(services)
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=False)
    save(out, "synthetic_calendar", calendar)
    save(out, "synthetic_claims", claims)
    save(out, "synthetic_risk", bounds)
    print("MATCH 759 prefixes / 108 synthetic positions / 27 event cases / 512 masks, 0 portfolio calls")
