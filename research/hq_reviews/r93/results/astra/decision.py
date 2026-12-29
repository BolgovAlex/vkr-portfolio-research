"""R93 Astra. Первое решение Келли и проверка свидетельства на одном срезе ZZ"""

from fractions import Fraction as Q
from hashlib import sha256
from importlib import util
from pathlib import Path
import sys

R93 = Path(__file__).resolve().parents[2]
ROOT = R93.parents[2]
R92 = R93.parent / "r92"
MANIFEST = "6d02a6e9e0ebd215fe44e2a2215181294808964a97816ecc20782f1f9fd95b23"


def inventory():
    data = (R93 / "astra.sha256").read_bytes()
    if sha256(data).hexdigest() != MANIFEST:
        raise ImportError("R93 astra.sha256")
    return {path: h for h, path in (line.split("  ", 1) for line in data.decode().splitlines())}


PINS = inventory()


def read_checked(path):
    if path.resolve() != path:
        raise ImportError(path.name)
    data = path.read_bytes()
    if sha256(data).hexdigest() != PINS[path.relative_to(ROOT).as_posix()]:
        raise ImportError(path.name)
    return data


def load(name, path):
    read_checked(path)
    spec = util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


kit = load("_astra93_kit", R93 / "kit.py")
late = load("_astra93_decision92", R92 / "results/astra/decision.py")
core = late.core
fields, need = core.fields, core.need
F, FLOOR = Q(3, 10_000), Q(1, 10**9)
ORDINAL = {"H": 16, "B": 4}
MODES = tuple("/".join(m) for m in core.MODES)


def initial(req):
    """Проверка привязки R93 нужна и для позднего вызова R92"""
    fields(req, core.REQUEST, "request")
    need(req["synthetic"] is True and req["model"] in ORDINAL and req["year"] in core.START,
         "request", "R93 synthetic H or B only")
    need(req["op"] == "decide" and req["date"] == req["signal"], "request", "operation or date")
    fields(req["matrix_sha256"], {"separate", "once"}, "matrix_sha256")
    ids, marks = req["active"], req["marks_cents"]
    need(type(ids) is list and type(marks) is dict, "snapshot", "active and marks required")
    need(req["forecast"]["signal"] == req["signal"], "forecast", "signal mismatch")
    need(ids == req["forecast"]["ids"], "active", "forecast order")
    first = req["signal"] == core.START[req["year"]]
    expected = {f"CUSIP.ZZ{i:07d}" for i in range(1, 17 if first else 18)}
    need(set(ids) <= expected and marks.keys() <= expected, "marks_cents", "unexpected issue")
    fields(marks, expected, "marks_cents")
    for code in sorted(expected):
        core.whole(marks[code], code, 1)
    kit.check_snapshot(req)
    return first


def opening(req):
    positions, nav = core.account(req)
    need(nav == 100_000_000_000 and all(n == 0 for n, _ in positions.values()),
         "account", "initial balance")
    matrices = core.scenarios.matrices((req["model"], req["signal"]), req["forecast"])
    for interp, matrix in matrices.items():
        need(matrix["sha256"] == req["matrix_sha256"][interp], interp, "matrix mismatch")
    return positions, nav, matrices, kit.digest(req)


def certificate(req, stamp, positions, nav, matrix, mode):
    """Четыре подтверждения. Начальные доли каждой позиции строго нулевые"""
    interp, current = mode
    ids, ordinal = req["active"], ORDINAL[req["model"]]
    k = ordinal - 1
    sid = ids[k]
    rows, c, e = core.scenarios.problem(ids, positions, Q(nav), matrix, current)
    need(not e and not any(c), sid, "nonzero initial shares")
    worst_other = max(v for row in rows for i, v in enumerate(row) if i != k)
    need(worst_other < 0, sid, "strict exclusion not established", "UNKNOWN")
    x = 1 / (10 + F)
    capital = 1 - F*x
    need(10*x == capital and x < core.V*capital and capital > 0, sid, "capital or caps")
    r = [row[k] for row in rows]
    gross = [1 + (v-F)*x for v in r]
    need(min(gross) >= FLOOR, sid, "scenario floor", "UNKNOWN")
    derivative = sum((v-F)/g for v, g in zip(r, gross, strict=True)) / len(r)
    need(derivative > 0, sid, "positive cap derivative not proved", "UNKNOWN")
    units = x * nav / positions[sid][1]
    result = dict(mode="/".join(mode), request_sha256=stamp, matrix_sha256=req["matrix_sha256"][interp],
                  signal=req["signal"], security_id=sid, ordinal=ordinal,
                  capital=str(capital), x=str(x), fee=str(F*x), total_slack=str(core.V*capital-x),
                  other_max=str(worst_other), negative=sum(v < 0 for v in r),
                  adverse=sum(g < 1 for g in gross), min_gross=str(min(gross)),
                  min_row=gross.index(min(gross))+1, derivative=str(derivative),
                  units=str(units), down=str(units-int(units)), up=str(int(units)+1-units))
    # Оставляем перевод доказанной цели в целые количества правилу R66
    records = dict(interp=interp, current=current, c=c, e=e,
                   face=["cap+" if i == k else "zero" for i in range(len(ids))],
                   x=[[x, x] if i == k else [Q(), Q()] for i in range(len(ids))],
                   hold_margin=[Q()]*len(ids))
    return result, records


def produce(req):
    if not initial(req):
        result = late.process(req)
        if result["status"] == "OK":
            check_late_floor(result)
        return result
    positions, nav, matrices, stamp = opening(req)
    proof, records = {}, {}
    for mode in core.MODES:
        rows = matrices[mode[0]]["rows"]
        proof["/".join(mode)], records[mode] = certificate(req, stamp, positions, nav, rows, mode)
    lots = core.rules.targets((req["model"], req["signal"]), req["active"], positions, Q(nav), records)
    targets = {v["security_id"]: dict(shares=v["target_shares"], rule=v["rule_status"]) for v in lots}
    return dict(status="OK", request_sha256=stamp, targets=targets, proof=proof)


def check_late_floor(answer):
    for mode in MODES:
        need(Q(answer["proof"][mode]["min_gross"]) >= FLOOR, mode, "scenario floor", "UNKNOWN")


def check_opening(req, proof, mode, rows, stamp, nav):
    """Проверяем предъявленную точку по бюджету, а производную через среднее 1/G"""
    fields(proof, {"mode", "request_sha256", "matrix_sha256", "signal", "security_id", "ordinal",
                   "capital", "x", "fee", "total_slack", "other_max", "negative", "adverse",
                   "min_gross", "min_row", "derivative", "units", "down", "up"}, mode)
    interp = mode.split("/")[0]
    need(proof["mode"] == mode and proof["matrix_sha256"] == req["matrix_sha256"][interp]
         and proof["signal"] == req["signal"] and proof["request_sha256"] == stamp,
         mode, "source binding")
    # Индекс восстанавливаем из столбцов, затем сверяем с планом
    columns = [list(map(Q, col)) for col in zip(*rows, strict=True)]
    candidates = [i for i, col in enumerate(columns) if max(col) >= 0]
    need(candidates == [ORDINAL[req["model"]]-1], mode, "exclusion of other positions")
    k, = candidates
    sid = req["active"][k]
    need(proof["security_id"] == sid and core.whole(proof["ordinal"], mode) == k+1,
         mode, "selected column")
    other = max(max(col) for i, col in enumerate(columns) if i != k)
    need(other < 0 and proof["other_max"] == str(other), mode, "other scenarios")
    x = core.rational(proof["x"], mode+"/x")
    a = core.rational(proof["capital"], mode+"/capital")
    need(0 < a <= 1 and x == a/10 and a + F*abs(x) == 1 and proof["fee"] == str(1-a),
         mode, "budget or cap")
    slack = Q(4, 5)*a - x
    need(slack > 0 and proof["total_slack"] == str(slack), mode, "exposure")
    r = columns[k]
    gross = [a + x*v for v in r]
    need(len(gross) == 60 and min(gross) >= FLOOR and proof["min_gross"] == str(min(gross))
         and core.whole(proof["min_row"], mode) == gross.index(min(gross))+1,
         mode, "scenario floor or witness")
    need(core.whole(proof["adverse"], mode) == sum(v < F for v in r)
         and core.whole(proof["negative"], mode) == sum(v < 0 for v in r), mode, "loss counts")
    derivative = (1 - sum(1/g for g in gross)/60)/x
    need(proof["derivative"] == str(derivative) and derivative > 0, mode, "log derivative")
    price = req["marks_cents"][sid]*10_000
    n, remainder = divmod(x*nav, price)
    need(proof["units"] == str(n+remainder/price) and proof["down"] == str(remainder/price)
         and proof["up"] == str(1-remainder/price), mode, "lot bounds")
    return sid, n


def check_answer(req, answer):
    first = initial(req)
    # Чужая дата или привязка остается конфликтом даже при неполном наборе целей
    if isinstance(answer, dict) and isinstance(answer.get("proof"), dict):
        stamp = kit.digest(req)
        for mode, record in answer["proof"].items():
            if isinstance(record, dict):
                if "request_sha256" in record:
                    need(record["request_sha256"] == stamp, mode, "foreign request")
                need(("A" if first else "capital") not in record, mode, "wrong proof branch")
    if not first:
        result = late.verify(req, answer)
        if result["status"] == "OK":
            check_late_floor(answer)
        return result
    positions, nav, matrices, stamp = opening(req)
    fields(answer, {"status", "targets", "proof", "request_sha256"}, "answer")
    need(answer["status"] == "OK" and answer["request_sha256"] == stamp, "answer", "request binding")
    fields(answer["proof"], set(MODES), "proof")
    fields(answer["targets"], set(positions), "targets")
    cells = {check_opening(req, answer["proof"][m], m, matrices[m.split("/")[0]]["rows"],
                           stamp, nav) for m in MODES}
    need(len(cells) == 1, "targets", "no common share cell", "UNKNOWN")
    (sid, n), = cells
    for code, target in answer["targets"].items():
        fields(target, {"shares", "rule"}, code)
        need(target["rule"] == "CELL" and core.whole(target["shares"], code) == (n if sid == code else 0),
             code, "unproved share target")
    return {"status": "OK"}


def process(request) -> dict:
    return core.dispatch(produce, request)


def verify(request, answer) -> dict:
    return core.dispatch(check_answer, request, answer)
