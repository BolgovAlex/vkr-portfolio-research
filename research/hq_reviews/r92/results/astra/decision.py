"""R92, Astra. Аналитическое решение H и B и проверка на одном срезе ZZ"""

from fractions import Fraction
from hashlib import sha256
from importlib import util
from pathlib import Path
import sys

R92 = Path(__file__).resolve().parents[2]
ROOT = R92.parents[2]
MANIFEST = "7292cf05a5ccfa3df79f038810db3a77511fdd59bf74179bacf15b2ca7f344a1"


def inventory():
    data = (R92 / "astra.sha256").read_bytes()
    if sha256(data).hexdigest() != MANIFEST:
        raise ImportError("R92 astra.sha256")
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
    spec.loader.exec_module(module)
    return module


# R84 при импорте сверяет свою опись, код R66 и формат. Старый вход не вызываем
kit = load("_astra92_kit", R92 / "kit.py")
core = load("_astra92_math", R92.parent / "r84/results/astra/decision.py")
need, fields = core.need, core.fields


def inspect(req):
    """Единственный вход в математику из обеих операций"""
    fields(req, core.REQUEST, "request")
    need(req["synthetic"] is True and req["model"] in core.CAP and req["year"] in core.START,
         "request", "R92 ZZ H or B only")
    need(req["date"] == req["signal"] and req["op"] == "decide", "request", "operation or date")
    fields(req["matrix_sha256"], {"separate", "once"}, "matrix_sha256")
    ids, marks = req["active"], req["marks_cents"]
    need(type(ids) is list and type(marks) is dict, "snapshot", "active and marks required")
    need(ids == req["forecast"]["ids"], "active", "forecast order")
    # После первого сигнала в отметках есть также выбывший выпуск
    expected = set(ids) if req["signal"] == core.START[req["year"]] else {
        f"CUSIP.ZZ{i:07d}" for i in range(1, 18)
    }
    need(set(ids) <= expected and marks.keys() <= expected, "marks_cents", "unexpected issue")
    fields(marks, expected, "marks_cents")
    for code in sorted(expected):
        core.whole(marks[code], code, 1)
    # Срез и обе матрицы проверяются заново, в том числе при предъявлении ответа
    kit.check_snapshot(req)
    positions, nav = core.account(req)
    matrices = core.scenarios.matrices((req["model"], req["signal"]), req["forecast"])
    for mode, record in matrices.items():
        need(record["sha256"] == req["matrix_sha256"][mode], mode, "binary64 matrix")
    return positions, nav, matrices, kit.digest(req)


def produce(req):
    positions, nav, matrices, stamp = inspect(req)
    proof, records = {}, {}
    for mode in core.MODES:
        rows = matrices[mode[0]]["rows"]
        proof["/".join(mode)], records[mode] = core.prove(req, stamp, positions, nav, rows, mode)
    result = core.rules.targets((req["model"], req["signal"]), req["active"],
                                positions, Fraction(nav), records)
    targets = {r["security_id"]: dict(shares=r["target_shares"], rule=r["rule_status"])
               for r in result}
    return dict(status="OK", request_sha256=stamp, targets=targets, proof=proof)


def check_answer(req, answer):
    """Проверка уравнений и целых ячеек без вызова функции получения решения"""
    positions, nav, matrices, stamp = inspect(req)
    fields(answer, {"status", "targets", "proof", "request_sha256"}, "answer")
    need(answer["status"] == "OK" and answer["request_sha256"] == stamp, "answer", "request binding")
    fields(answer["proof"], core.KEYS, "proof")
    fields(answer["targets"], set(positions), "targets")
    checked = [core.check_record(req, positions, nav, matrices[m[0]]["rows"], m,
                                 answer["proof"]["/".join(m)], stamp) for m in core.MODES]
    for code, (held, _) in positions.items():
        target = answer["targets"][code]
        fields(target, {"shares", "rule"}, code)
        n = core.whole(target["shares"], code)
        signs = {edges.get(code) for _, edges in checked}
        need(len(signs) == 1, code, "conflicting faces")
        if signs == {0}:
            need(held > 0 and n == held and target["rule"] == "HOLD", code, "positive hold")
        else:
            lots = [units[code] for units, _ in checked]
            need(int(min(lots)) == int(max(lots)), code, "no common share cell", "UNKNOWN")
            need(target["rule"] == "CELL" and n <= min(lots) and max(lots) < n+1,
                 code, "share cell")
    return {"status": "OK"}


def process(request) -> dict:
    return core.dispatch(produce, request)


def verify(request, answer) -> dict:
    return core.dispatch(check_answer, request, answer)
