"""Чтение свидетельств без загрузки решателя и без доверия к коду из work"""
from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext

from .common import (FEE, U, V, MODES, TARGET, Reject, amount, digest, encode, read_json,
                     require, rows, same_keys, table)
from .proof import certify, targets
from .scenarios import problem
from .task import source_record, tree

REPORT = ("source.json", "candidate.json", "proof.json")


def trace(key, record):
    """Проверка структуры и пределов журнала без повтора шагов Ньютона"""
    fields = "interp current matrix_sha256 face inverse center levels primal auxiliary residuals".split()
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
    if record["face"].count("buy") <= 1:
        require(not residuals, key, "no free coordinates")
    else:
        require(1 <= len(residuals) <= 12, key, "refinement checks")
        values = [amount(x, key)*10**55 for x in residuals]
        require(all(x > 1 for x in values[:-1]) and 0 <= values[-1] <= 1, key, "residuals")


def claimed_point(key, record, c, e):
    """Проверяем только заявленные признаки, без поиска или замены грани"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 64, ROUND_HALF_EVEN
        def decimal(q):
            return D(q.numerator) / D(q.denominator)
        tol = D("1e-11")
        x = list(map(D, record["primal"]))
        d = list(map(D, record["auxiliary"]))
        capital = 1 - decimal(FEE) * (decimal(e) + sum(d))
        require(abs(sum(x)-decimal(V)*capital) <= tol, key, "claimed total")
        for i, (v, label, old) in enumerate(zip(x, record["face"], c, strict=True)):
            require(label in ("buy", "hold", "zero", "cap+", "cap-"), key+(i+1,),
                    "unsupported face", "UNKNOWN")
            delta = v - decimal(old)
            at_cap = abs(v-decimal(U)*capital) <= tol
            valid = ((label == "zero" and abs(v) <= tol) or
                     (v > tol and at_cap and ((label == "cap+" and delta > tol) or
                                              (label == "cap-" and delta < -tol))) or
                     (v > tol and not at_cap and ((label == "hold" and abs(delta) <= tol) or
                                                  (label == "buy" and delta > tol))))
            require(valid, key+(i+1,), "candidate contradicts claimed face")


def audit_face(key, proof, c, e):
    """Контроль исходных равенств в координатах портфеля, без исключения множителей"""
    face = proof["face"]
    x = [(lo + hi) / 2 for lo, hi in proof["x"]]
    A = proof["A"]
    turnover = e + sum(abs(v - old) for v, old in zip(x, c, strict=True))
    require(A == 1 - FEE * turnover and proof["T"] == turnover and sum(x) == V * A,
            key, "primal identity")
    lam, h = proof["lambda"], proof["h"]
    for bound in (0, 1):
        fee = FEE * (proof["q"][bound] + V * lam[bound]
                     + U * sum(b[bound] for b in proof["beta"]))
        require(fee <= h[0] if not bound else fee >= h[1], key, "dual fee enclosure")
    for i, label in enumerate(face):
        row = key + (i,)
        lo, hi = proof["x"][i]
        beta, alpha, g = (proof[k][i] for k in ("beta", "alpha", "g"))
        require(0 <= lo <= hi <= U * A and beta[0] >= 0 and alpha[0] >= 0
                and (not beta[1] or lo == U * A) and (not alpha[1] or hi == 0),
                row, "complementarity")
        # g − λ − β + α принадлежит h ∂|x − c|, для удержания нужен строгий зазор
        l = g[0] - lam[1] - beta[1] + alpha[0]
        r = g[1] - lam[0] - beta[0] + alpha[1]
        if label == "hold":
            require(lo == hi == c[i] and -h[0] < l <= r < h[0], row, "hold subgradient")
        else:
            sale = hi < c[i]
            require(sale == (label == "cap-" or (label == "zero" and c[i] > 0)),
                    row, "wrong sale side")
            low, high = (-h[1], -h[0]) if sale else h
            require(l <= high and low <= r, row, "stationarity enclosure")


def verify_math(task, candidates: list[dict], proofs: list[dict]):
    key, ids = task.key, task.ids
    for name, items in (("candidate", candidates), ("proof", proofs)):
        require(type(items) is list and len(items) == 4, key+(name,), "four representations required")
        require([(v["interp"], v["current"]) for v in items] == list(MODES), key+(name,), "modes")
    checked = {}
    for mode, candidate, proof in zip(MODES, candidates, proofs, strict=True):
        row = key + mode
        matrix = task.matrices[mode[0]]
        require(candidate["matrix_sha256"] == proof["matrix_sha256"] == matrix["sha256"],
                row, "matrix mismatch")
        trace(row, candidate)
        R, c, e = problem(ids, task.positions, task.nav, matrix["rows"], mode[1])
        claimed_point(row, candidate, c, e)
        for name, value in (("c", c), ("e", e)):
            require(encode(proof[name]) == encode(value), row+(name,), "current shares mismatch")
        fresh = certify(row, ids, R, c, e, candidate, matrix["sha256"])
        require(encode(fresh) == encode(proof), row, "certificate mismatch")
        audit_face(row, fresh, c, e)
        checked[mode] = fresh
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
