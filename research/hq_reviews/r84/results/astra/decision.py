"""R84 Astra. Одна заданная грань Келли, без численного решения и чтения годовых данных"""

from datetime import date
from fractions import Fraction as Q
from hashlib import sha256
from importlib import import_module, util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
R84 = HERE.parents[1]
R66 = R84.parent/"r66/results/astra/kelly"
INPUTS = "e72fb20cbc499205422f213fd19f94030708abfeb01d54e7c348822bb08e23bb"
CAP = {"H": (1, 2, 3, 16), "B": (2, 3, 4, 5)}
START = {"2019": "2018-12-31", "2021": "2020-12-31"}
BOOK = {"model", "date", "nav_micro", "cash_micro", "stock", "marks_cents", "rights", "unsettled"}
REQUEST = {"op", "synthetic", "year", "signal", "date", "model", "account", "active", "marks_cents",
           "next_session", "forecast", "matrix_sha256"}


def inventory():
    data = (HERE/"inputs.sha256").read_bytes()
    if sha256(data).hexdigest() != INPUTS:
        raise ImportError("inputs.sha256")
    return {path: h for h, path in (line.split("  ", 1) for line in data.decode().splitlines())}


def checked(root, path, pins):
    if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != pins[path.relative_to(root).as_posix()]:
        raise ImportError(path.name)


def load_sources():
    pins = inventory()
    for path in [R84/"kit.py", R84/"shared/bindings.json",
                 *(R66/(n+".py") for n in ("__init__", "common", "scenarios", "geometry", "proof"))]:
        checked(ROOT, path, pins)

    def load(name, path):
        spec = util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(name)
        module = util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    helper = load("_astra84_kit", R84/"kit.py")
    pkg = load("_astra84_r66", R66/"__init__.py")
    return helper, import_module(pkg.__name__+".scenarios"), import_module(pkg.__name__+".proof")


kit, scenarios, rules = load_sources()
F, U, V = rules.FEE, rules.U, rules.V
MODES = tuple(rules.MODES)
KEYS = {f"{m}/{p}" for m, p in MODES}


class Refusal(ValueError):
    def __init__(self, key, reason, status):
        super().__init__(reason)
        self.reply = dict(status=status, issues=[dict(key=key, reason=reason)])


def need(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(key, reason, status)


def fields(obj, names, key):
    need(obj is not None, key, "missing object", "UNKNOWN")
    need(type(obj) is dict, key, "object required")
    absent = set(names)-obj.keys()
    if absent:
        raise Refusal(key+"/"+min(absent), "missing field", "UNKNOWN")
    need(obj.keys() == set(names), key, "unexpected fields")


def whole(n, key, minimum=0):
    need(n is not None, key, "missing number", "UNKNOWN")
    need(type(n) is int and n >= minimum, key, "integer or range")
    return n


def day(value, key):
    need(type(value) is str and date.fromisoformat(value).isoformat() == value, key, "date")
    return value


def pending(entries, name, start, signal, marks):
    need(type(entries) is list, name, "list required")
    term = "planned" if name == "rights" else "release"
    seen = set()
    total = 0
    for i, item in enumerate(entries):
        key = f"account/{name}/{i}"
        fields(item, {"security_id", "origin", term, "amount_micro"}, key)
        code, origin = item["security_id"], day(item["origin"], key)
        need(code in marks and start < origin <= signal and (code, origin) not in seen, key, "identity or date")
        seen.add((code, origin))
        due = item[term]
        if due != "OUTSIDE":
            day(due, key)
            need(origin <= due and due[:4] == signal[:4], key, "term outside year")
            if term == "release":
                need(due > signal, key, "released proceeds")
        total += whole(item["amount_micro"], key)
    return total


def account(req):
    book, marks = req["account"], req["marks_cents"]
    fields(book, BOOK, "account")
    signal, start = req["signal"], START[req["year"]]
    need(book["model"] == req["model"] and book["date"] == signal, "account", "model or date")
    need(type(book["stock"]) is dict and type(book["marks_cents"]) is dict, "account", "position tables")
    stock: dict[str, int] = book["stock"]
    prices: dict[str, int] = book["marks_cents"]
    fields(prices, set(stock), "account/marks_cents")
    nav = whole(book["nav_micro"], "nav_micro", 1)
    value = whole(book["cash_micro"], "cash_micro")
    for code, n in stock.items():
        need(type(code) is str and code, "stock", "issue code")
        whole(n, code, 1)
        need(code in marks and whole(prices[code], code, 1) == marks[code], code, "mark or issue")
        value += n*prices[code]*10000
    for name in ("rights", "unsettled"):
        value += pending(book[name], name, start, signal, marks)
    need(nav == value, "nav_micro", "NAV identity")
    if signal == start:
        need(not stock and not book["rights"] and not book["unsettled"] and nav == 100_000_000_000,
             "account", "initial balance")
    codes = req["active"]+sorted(set(stock)-set(req["active"]))
    return {k: (stock.get(k, 0), marks[k]*10000) for k in codes}, nav


def inspect(req):
    fields(req, REQUEST, "request")
    need(req["synthetic"] is True and req["model"] in CAP and req["year"] in START,
         "request", "R84 synthetic H or B only")
    need(req["date"] == req["signal"] and req["op"] == "decide", "request", "operation or date")
    fields(req["matrix_sha256"], {"separate", "once"}, "matrix_sha256")
    checked(ROOT, kit.BINDINGS, inventory())
    kit.check_snapshot(req)
    positions, nav = account(req)
    matrices = scenarios.matrices((req["model"], req["signal"]), req["forecast"])
    for mode, record in matrices.items():
        need(record["sha256"] == req["matrix_sha256"][mode], mode, "binary64 matrix")
    return positions, nav, matrices


def side(d):
    return int(d > 0)-int(d < 0)


def solve_budget(c, e, cap):
    """Знаки из монотонного бюджета в четырех точках излома, без перебора граней"""
    def budget(a):
        return a+F*(e+sum(abs((U*a if i in cap else 0)-ci) for i, ci in enumerate(c)))-1

    z = [-side(budget(ci/U)) if i in cap else -side(ci) for i, ci in enumerate(c)]
    denom = 1+F*U*sum(z[i] for i in cap)
    a = (1-F*e+F*sum(s*ci for s, ci in zip(z, c)))/denom
    x = [U*a if i in cap else Q(0) for i in range(16)]
    need(a > 0 and not budget(a) and all(t == side(w-v) for t, w, v in zip(z, x, c)),
         "budget", "inconsistent turnover")
    return a, x, z, denom


def prove(req, stamp, positions, nav, matrix, mode):
    interp, current = mode
    ids, caps = req["active"], CAP[req["model"]]
    cap = {n-1 for n in caps}
    rows, c, e = scenarios.problem(ids, positions, Q(nav), matrix, current)
    need(e+sum(c) <= 1, current, "input simplex")
    a, x, z, denom = solve_budget(c, e, cap)
    t = e+sum(abs(v-w) for v, w in zip(x, c))
    slack = V*a-sum(x)
    slope = 1-F*U*len(cap)
    need(min(slack, slope, denom) > 0, "face", "budget slope or aggregate slack", "UNKNOWN")
    # Для каждой строки бюджетная цена капитала своя, границы проверяем на всех строках
    b = [1+U*sum(r[i] for i in cap) for r in rows]
    kappa = [v/denom for v in b]
    need(min(b) > 0, "gross", "log domain", "UNKNOWN")
    margins, witnesses, labels = [], [], []
    for i, s in enumerate(z):
        direction = 1 if i in cap else -1
        values = [direction*(r[i]-F*price*s) for r, price in zip(rows, kappa)]
        margin = min(values)
        need(margin > 0, ids[i], "strict sign unproved", "UNKNOWN")
        margins.append(str(margin))
        witnesses.append(values.index(margin)+1)
        labels.append({1: "cap+", -1: "cap-", 0: "cap_hold"}[s] if i in cap else "zero")
    units = {name: str((x[i] if i < 16 else Q(0))*nav/p)
             for i, (name, (_, p)) in enumerate(positions.items())}
    proof = dict(request_sha256=stamp, matrix_sha256=req["matrix_sha256"][interp],
                 mode="/".join(mode), cap=list(caps), c=list(map(str, c)), e=str(e), z=z,
                 A=str(a), T=str(t), x=list(map(str, x)), D=str(denom), slope_floor=str(slope),
                 total_slack=str(slack), min_gross=str(a*min(b)), min_kappa=str(min(kappa)),
                 margins=margins, first_rows=witnesses, units=units)
    # Удержанный потолок имеет z=0. Во всех строках f kappa_s / G_s = f / (AD)
    records = dict(interp=interp, current=current, c=c, e=e, face=labels,
                   x=[[v, v] for v in x], hold_margin=[F/(a*denom) if v == "cap_hold" else Q(0)
                                                       for v in labels])
    return proof, records


def produce(req):
    positions, nav, matrices = inspect(req)
    stamp = kit.digest(req)
    proof, records = {}, {}
    for mode in MODES:
        matrix = matrices[mode[0]]["rows"]
        proof["/".join(mode)], records[mode] = prove(req, stamp, positions, nav, matrix, mode)
    result = rules.targets((req["model"], req["signal"]), req["active"], positions, Q(nav), records)
    targets = {r["security_id"]: dict(shares=r["target_shares"], rule=r["rule_status"]) for r in result}
    return dict(status="OK", request_sha256=stamp, targets=targets, proof=proof)


def dispatch(fn, *args):
    try:
        return fn(*args)
    except Refusal as exc:
        return exc.reply
    except rules.Reject as exc:
        body = exc.body
        key = "/".join(map(str, body["key"]))
        return dict(status=body["status"], issues=[dict(key=key or "request", reason=body["reason"])])
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, AttributeError,
            RecursionError, OSError, ImportError) as exc:
        return dict(status="STOP", issues=[dict(key="input", reason=str(exc) if type(exc) is ValueError
                                                  else type(exc).__name__)])


def process(request) -> dict:
    return dispatch(produce, request)


# Независимая проверка не вызывает produce, prove, solve_budget и перевод количеств R66
CLAIMS = {"request_sha256", "matrix_sha256", "mode", "cap", "c", "e", "z", "A", "T", "x", "D",
          "slope_floor", "total_slack", "min_gross", "min_kappa", "margins", "first_rows", "units"}


def rational(raw, key):
    need(raw is not None, key, "missing fraction", "UNKNOWN")
    need(type(raw) is str, key, "fraction string")
    value = Q(raw)
    need(str(value) == raw, key, "noncanonical fraction")
    return value


def check_record(req, positions, nav, rows, mode, proof, stamp):
    """Проверяем данную точку по исходному бюджету и опорным неравенствам каждой строки"""
    name = "/".join(mode)
    fields(proof, CLAIMS, name)
    need(proof["mode"] == name and proof["request_sha256"] == stamp and
         proof["matrix_sha256"] == req["matrix_sha256"][mode[0]], name, "source binding")
    ids = req["active"]
    # Номера выбираются по подтвержденным тройкам, независимо от формулы выдачи
    triples = req["forecast"]["forecasts"][kit.METHOD[req["model"]]]
    cap = [i for i, t in enumerate(triples) if min(t) > 0]
    need(len(cap) == 4 and type(proof["cap"]) is list and all(type(i) is int for i in proof["cap"])
         and proof["cap"] == [i+1 for i in cap], name, "cap set")
    for field in ("x", "c", "z", "margins", "first_rows"):
        values = proof[field]
        need(type(values) is list and len(values) == 16, name+"/"+field, "vector size")
    fields(proof["units"], set(positions), name+"/units")
    initial = {k: Q(n*p, nav) for k, (n, p) in positions.items()}
    if mode[1] == "binary64":
        initial = {k: Q.from_float(float(v)) for k, v in initial.items()}
    c = [initial[k] for k in ids]
    e = sum((v for k, v in initial.items() if k not in ids), Q(0))
    need(sum(c)+e <= 1 and proof["c"] == list(map(str, c)) and proof["e"] == str(e),
         name, "starting positions")
    a = rational(proof["A"], name+"/A")
    x = [rational(v, name+"/x") for v in proof["x"]]
    need(0 < a <= 1 and all(v == (a/10 if i in cap else 0) for i, v in enumerate(x)), name, "face")
    t = e+sum(abs(x[i]-c[i]) for i in range(16))
    need(proof["T"] == str(t) and a+F*t == 1, name, "absolute budget")
    need(V*a > sum(x) and proof["total_slack"] == str(V*a-sum(x)), name, "total exposure")
    z = proof["z"]
    for i, s in enumerate(z):
        d = x[i]-c[i]
        need(type(s) is int and s in (-1, 0, 1) and s*d == abs(d) and (d != 0 or s == 0),
             name+"/"+ids[i], "trade or subgradient")
    floor_slope = 1-U*F*len(cap)
    denom = 1+F*sum(z[i] for i in cap)/10
    need(denom >= floor_slope > 0 and proof["slope_floor"] == str(floor_slope)
         and proof["D"] == str(denom), name, "unique capital")
    # Считаем G по вектору x. Из равенства G = A D kappa получаем цену бюджета
    # и проверяем ее через отдельное уравнение для координаты A
    min_gross, min_price = None, None
    minima, witnesses = {}, {}
    for number, row in enumerate(rows, 1):
        gross = a+sum(Q(r)*v for r, v in zip(row, x))
        price = gross/(a*denom)
        need(gross > 0 and price > 0, name, "positive multipliers")
        if min_gross is None or gross < min_gross:
            min_gross, min_price = gross, price
        beta = Q(0)
        for i, r in enumerate(row):
            residual = Q(r)-F*price*z[i]
            margin = residual if i in cap else -residual
            need(margin > 0, name+"/"+ids[i], "strict supporting sign")
            if i in cap:
                beta += residual
            if i not in minima or margin < minima[i]:
                minima[i], witnesses[i] = margin, number
        need(price == 1+U*beta, name, "capital multiplier")
    need(proof["min_gross"] == str(min_gross) and proof["min_kappa"] == str(min_price), name, "scenario floor")
    need(proof["margins"] == [str(minima[i]) for i in range(16)] and
         all(type(i) is int for i in proof["first_rows"]) and
         proof["first_rows"] == [witnesses[i] for i in range(16)], name, "sign witnesses")
    units = {code: (x[ids.index(code)]*nav/p if code in ids else Q(0))
             for code, (_, p) in positions.items()}
    need(proof["units"] == {code: str(v) for code, v in units.items()}, name, "units")
    return units, {ids[i]: z[i] for i in cap}


def check_answer(req, answer):
    positions, nav, matrices = inspect(req)
    if answer is None:
        raise Refusal("proof", "missing evidence", "UNKNOWN")
    fields(answer, {"status", "targets", "proof", "request_sha256"}, "answer")
    stamp = kit.digest(req)
    need(answer["status"] == "OK" and answer["request_sha256"] == stamp, "answer", "request binding")
    fields(answer["proof"], KEYS, "proof")
    fields(answer["targets"], set(positions), "targets")
    checked_modes = [check_record(req, positions, nav, matrices[m[0]]["rows"], m,
                                  answer["proof"]["/".join(m)], stamp) for m in MODES]
    for code, (held, _) in positions.items():
        target = answer["targets"][code]
        fields(target, {"shares", "rule"}, code)
        n = whole(target["shares"], code)
        signs = {edges.get(code) for _, edges in checked_modes}
        need(len(signs) == 1, code, "conflicting faces")
        if signs == {0}:
            # Здесь удержание положительно, z=0 строго внутри [-1,1]
            need(held > 0 and n == held and target["rule"] == "HOLD", code, "positive hold")
        else:
            lots = [u[code] for u, _ in checked_modes]
            need(int(min(lots)) == int(max(lots)), code, "no common share cell", "UNKNOWN")
            need(target["rule"] == "CELL" and n <= min(lots) and max(lots) < n+1, code, "share cell")
    return {"status": "OK"}


def verify(request, answer) -> dict:
    return dispatch(check_answer, request, answer)
