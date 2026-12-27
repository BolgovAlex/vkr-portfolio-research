"""Команда для отдельного будущего допуска, в R66 не выполняется"""
import sys
import hashlib
import json
from pathlib import Path


def main():
    if (len(sys.argv) != 2 or not sys.flags.isolated or not sys.flags.no_site
            or not sys.dont_write_bytecode or Path(__file__).resolve().parent != Path.cwd()):
        return 2
    raw = Path("plan.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != sys.argv[1]:
        return 2
    pins = json.loads(raw)["files"]
    for name in ("__init__", "common", "geometry", "scenarios", "task", "proof", "search"):
        path = Path("kelly") / (name + ".py")
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != pins.get(path.as_posix()):
            return 2
    sys.path.insert(0, str(Path.cwd()))
    from kelly.common import MODES, TARGET, Reject, digest, encode, table
    from kelly.task import read_task, source_record
    from kelly.scenarios import problem
    from kelly.proof import certify, targets
    from kelly.search import search

    plan_hash = sys.argv[1]
    task = read_task(Path.cwd(), plan_hash)
    out = Path("out")
    out.mkdir()
    status, candidates, proofs, errors = [], [], {}, []

    def write(name, value):
        (out / name).write_bytes(encode(value))

    def refuse(key, err):
        if isinstance(err, Reject):
            return err.body
        return dict(status="UNKNOWN" if isinstance(err, ArithmeticError) else "STOP",
                    key=list(key), reason=type(err).__name__ + " " + str(err))

    write("source.json", source_record(task, plan_hash))
    for mode in MODES:
        key = task.key + mode
        matrix = task.matrices[mode[0]]
        candidate = dict(interp=mode[0], current=mode[1], matrix_sha256=matrix["sha256"])
        candidates.append(candidate)
        try:
            R, c, e = problem(task.ids, task.positions, task.nav, matrix["rows"], mode[1])
            search(key, R, c, e, candidate)
            proofs[mode] = certify(key, task.ids, R, c, e, candidate, matrix["sha256"])
            status.append(dict(key=key, status="PASS"))
        except Exception as err:
            failure = refuse(key, err)
            status.append(failure)
            errors.append(failure)
        write("candidate.json", candidates)
        write("proof.json", list(proofs.values()))
    if not errors:
        try:
            data = targets(task.key, task.ids, task.positions, task.nav, proofs)
            (out / "targets.csv").write_bytes(table(TARGET, data))
        except Exception as err:
            errors.append(refuse(task.key, err))
    result = "PASS" if not errors else ("STOP" if any(r["status"] == "STOP" for r in errors) else "UNKNOWN")
    files = {f.name: digest(f.read_bytes()) for f in out.iterdir()}
    write("status.json", dict(key=task.key, status=result, representations=status, files=files,
                              errors=errors, searches=len(candidates), proofs=len(proofs)))
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[result]


if __name__ == "__main__":
    raise SystemExit(main())
