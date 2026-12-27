"""Чтение свидетельств без загрузки решателя и без доверия к коду из work"""
from fractions import Fraction as Q
from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext

from .common import (FEE, U, V, MODES, TARGET, Reject, amount, digest, encode, read_json,
                     require, rows, same_keys, table)
from .proof import certify, targets
from .scenarios import problem
from .task import source_record, tree

REPORT = ("source.json", "candidate.json", "proof.json")


def trace(key, record):
    """Проверка структуры и пределов журнала без повтора шагов Ньютона"""
    fields = "interp current matrix_sha256 face total rank dimension free dependent inverse center levels primal auxiliary residuals".split()
    same_keys(key, record, fields, "candidate field")
    for field in ("primal", "auxiliary"):
        require(type(record[field]) is list and len(record[field]) == 16, key+(field,), "dimension")
        for value in record[field]:
            require(amount(value, key) > 0, key+(field,), "nonpositive barrier point")
    levels = record["levels"]
    require(type(levels) is list and len(levels) == 20, key, "barrier levels")
    for k, item in enumerate(levels, 3):
        n = item["checks"]
        require(type(item["k"]) is int and item["k"] == k and type(n) is int and 1 <= n <= 80,
                key+(k,), "Newton checks")
        require(type(item["trials"]) is list and len(item["trials"]) == n-1 and
                all(type(t) is int and 1 <= t <= 64 for t in item["trials"]), key+(k,), "line trials")
        require(0 <= amount(item["decrement2"], key) * 10**(k+8) <= 1, key+(k,), "decrement")
    residuals = record["residuals"]
    require(type(residuals) is list and type(record["face"]) is list, key, "refinement fields")
    require(type(record["dimension"]) is int and 0 <= record["dimension"] <= 16, key, "dimension")
    if not record["dimension"]:
        require(not residuals, key, "no free coordinates")
    else:
        require(1 <= len(residuals) <= 12, key, "refinement checks")
        values = [amount(x, key)*10**55 for x in residuals]
        require(all(x > 1 for x in values[:-1]) and 0 <= values[-1] <= 1, key, "residuals")


def claimed_point(key, record, c, e):
    """Восстанавливаем признаки из записанного состояния независимо от search"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 64, ROUND_HALF_EVEN
        def decimal(q):
            return D(q.numerator) / D(q.denominator)
        tol = D("1e-11")
        x = list(map(D, record["primal"]))
        d = list(map(D, record["auxiliary"]))
        capital = 1 - decimal(FEE) * (decimal(e) + sum(d))
        gap = decimal(V)*capital - sum(x)
        require(capital > 0 and gap >= -tol and record["total"] is (abs(gap) <= tol),
                key, "claimed total")
        for i, (v, label, old) in enumerate(zip(x, record["face"], c, strict=True)):
            delta = v - decimal(old)
            cap = decimal(U)*capital
            at_cap = abs(v-cap) <= tol
            if abs(v) <= tol:
                expected = "zero"
            elif abs(delta) <= tol:
                expected = "cap_hold" if at_cap else "hold"
            elif delta > 0:
                expected = "cap+" if at_cap else "buy"
            else:
                expected = "cap-" if at_cap else "sell"
            require(v <= cap + tol and label == expected, key+(i+1,), "candidate contradicts claimed face")


def audit_face(key, proof, c, e):
    """Независимые тождества в исходных координатах для центра и всех направлений"""
    labels, cols = proof["face"], proof["columns"]
    bounds = [proof["A"], *proof["x"]]
    mid = [(lo+hi)/2 for lo, hi in bounds]
    A, *x = mid
    radius = proof["radius"]
    for i, (lo, hi) in enumerate(bounds):
        require(hi-lo == 2*radius*sum(abs(d[i]) for d in cols), key+(i,), "box width")
    T = e + sum(abs(v - old) for v, old in zip(x, c))
    require(A == 1-FEE*T and T == proof["T"] and A > 0, key, "primal identity")
    sides = [(v > t)-(v < t) for v, t in zip(x, c)]
    for d in cols:
        require(d[0] == -FEE*sum(s*v for s, v in zip(sides, d[1:])), key, "absolute derivative")
    if proof["total"]:
        require(sum(x) == V*A and all(sum(d[1:]) == V*d[0] for d in cols), key, "total equality")
    else:
        require(sum(x) + radius*sum(abs(sum(d[1:])-V*d[0]) for d in cols) < V*A
                and proof["lambda"] == (0, 0), key, "inactive total")
    for j, label in enumerate(labels, 1):
        row = key+(j,)
        lo, hi = bounds[j]
        cap, kink = label.startswith("cap"), label in ("hold", "cap_hold")
        alpha, beta = proof["alpha"][j-1], proof["beta"][j-1]
        if cap:
            require(beta[0] > 0 and mid[j] == U*A and all(d[j] == U*d[0] for d in cols),
                    row, "cap complementarity")
        else:
            require(beta == (0, 0) and mid[j]+radius*sum(abs(d[j]-U*d[0]) for d in cols) < U*A,
                    row, "inactive cap")
        if label == "zero":
            require(lo == hi == 0 and alpha[0] > 0, row, "zero complementarity")
        else:
            require(lo > 0 and alpha == (0, 0), row, "inactive zero")
        if kink:
            require(lo == hi == c[j-1] and proof["hold_margin"][j-1] > 0, row, "strict kink")
        elif label != "zero":
            require(hi < c[j-1] if label in ("sell", "cap-") else lo > c[j-1], row, "trade side")
    # Сравниваем коэффициенты исходных уравнений, а не пересечение интервалов
    forms = proof["dual_forms"]
    tangent = dict(zip(proof["free"], cols, strict=True))
    for k in range(18):
        def value(name):
            return forms[name][k] if name in forms else Q()
        price = value("budget")
        target = lambda j: Q(int(k == j+1)) - (tangent[j][k-1] if k and j in tangent else 0)
        require(price - V*value("total") - U*sum(value(f"cap/{i}") for i in range(1, 17))
                == target(0), key, "capital stationarity")
        for i, side in enumerate(sides, 1):
            require(target(i) == value("total") + value(f"cap/{i}") + value(f"zero/{i}")
                    + value(f"hold/{i}") + FEE*side*price, key+(i,), "stationarity")


def verify_one(task, mode, candidate, proof):
    """Математическая часть, журнал исполнения проверяется отдельно в verify_math"""
    key, ids = task.key, task.ids
    for data in (candidate, proof):
        require((data["interp"], data["current"]) == mode, key, "claim mode")
    row = key + mode
    matrix = task.matrices[mode[0]]
    require(candidate["matrix_sha256"] == proof["matrix_sha256"] == matrix["sha256"],
            row, "matrix mismatch")
    R, c, e = problem(ids, task.positions, task.nav, matrix["rows"], mode[1])
    claimed_point(row, candidate, c, e)
    for field in ("rank", "free", "dimension", "dependent", "face", "total", "center", "inverse"):
        require(encode(proof[field]) == encode(candidate[field]), row+(field,), "claim mismatch")
    for name, value in (("c", c), ("e", e)):
        require(encode(proof[name]) == encode(value), row+(name,), "current shares mismatch")
    fresh = certify(row, ids, R, c, e, candidate, matrix["sha256"])
    require(encode(fresh) == encode(proof), row, "certificate mismatch")
    audit_face(row, fresh, c, e)
    return fresh


def verify_math(task, candidates: list[dict], proofs: list[dict]):
    key, ids = task.key, task.ids
    for name, items in (("candidate", candidates), ("proof", proofs)):
        require(type(items) is list and len(items) == 4, key+(name,), "four representations required")
        require([(v["interp"], v["current"]) for v in items] == list(MODES), key+(name,), "modes")
    checked = {}
    for mode, candidate, proof in zip(MODES, candidates, proofs, strict=True):
        trace(key+mode, candidate)
        checked[mode] = verify_one(task, mode, candidate, proof)
    return targets(key, ids, task.positions, task.nav, checked)


def verify_targets(task, path, expected):
    issued = list(rows(path, TARGET))
    key = task.key
    same_keys(key, [r["security_id"] for r in issued], task.positions, "target")
    require(len(issued) == len(expected), key, "duplicate target")
    result = {}
    for row, control in zip(issued, expected, strict=True):
        name = control["security_id"]
        require(row == {k: str(v) for k, v in control.items()}, key+(name,), "target mismatch")
        result[name] = dict(rule=control["rule_status"], shares=control["target_shares"])
        if name not in task.ids:
            require(result[name] == dict(rule="CELL", shares=0), key+(name,), "mandatory exit")
    require(table(TARGET, expected) == path.read_bytes(), key, "target encoding")
    return result


def verify(work, task, files):
    out = work / "out"
    require(not out.is_symlink() and out.is_dir(), task.key+("out",), "NO_EXECUTION")
    names: list[str] = list(REPORT)
    if (out / "targets.csv").is_file():
        names.append("targets.csv")
    evidence = ["out/" + n for n in names + ["status.json"]]
    tree(work, [*files, *evidence])
    for name, value in files.items():
        require((work / name).read_bytes() == value, task.key+(name,), "stage changed")
    source = source_record(task, digest(files["plan.json"]))
    require((out / "source.json").read_bytes() == encode(source), task.key, "source binding")
    status = read_json(out / "status.json")
    hashes = {n: digest((out / n).read_bytes()) for n in names}
    require(status["key"] == list(task.key) and status["files"] == hashes, task.key, "evidence binding")
    if status["status"] in ("UNKNOWN", "STOP"):
        require("targets.csv" not in names and status["errors"], task.key, "inconsistent refusal")
        error = next((e for e in status["errors"] if e["status"] == status["status"]), None)
        if error is None:
            raise Reject(task.key, "inconsistent refusal")
        require(error["key"][:2] == list(task.key) and type(error["reason"]) is str
                and error["reason"], task.key, "invalid refusal")
        raise Reject(tuple(error["key"]), error["reason"], status["status"])
    expected = dict(key=task.key, status="PASS", errors=[], proofs=4, searches=4, files=hashes,
                    representations=[dict(key=task.key+mode, status="PASS") for mode in MODES])
    require("targets.csv" in names and encode(expected) == (out / "status.json").read_bytes(),
            task.key, "incomplete status or no targets")
    targets_checked = verify_math(task, read_json(out / "candidate.json"), read_json(out / "proof.json"))
    result = verify_targets(task, out / "targets.csv", targets_checked)
    return dict(status="OK", searches=4, targets=result,
                evidence={n: digest((work / n).read_bytes()) for n in evidence})
