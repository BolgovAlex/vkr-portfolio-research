"""Одна книга и дата, без импорта прежних результатов"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MODES, TARGET, Reject, encode, table
from scenarios import load, problem
from proof import certify, targets
from search import search


def refusal(key, err):
    if isinstance(err, Reject):
        return err.body
    missing = isinstance(err, (ArithmeticError, FileNotFoundError, PermissionError))
    return dict(status="UNKNOWN" if missing else "STOP", key=list(key),
                reason=type(err).__name__+" "+str(err))


def run(folder, out):
    out.mkdir()
    status, candidates, proofs, errors = [], [], {}, []
    group = (folder.name,)
    try:
        group, ids, positions, nav, matrices, hashes = load(folder)
        (out/"source.json").write_bytes(encode(dict(key=group, ids=ids, sha256=hashes)))
        for interp, current in MODES:
            key = group+(interp, current)
            matrix = matrices[interp]
            record = dict(interp=interp, current=current, matrix_sha256=matrix["sha256"])
            candidates.append(record)
            try:
                R, c, e = problem(ids, positions, nav, matrix["rows"], current)
                search(key, R, c, e, record)
                proofs[interp, current] = certify(key, ids, R, c, e, record, matrix["sha256"])
                status.append(dict(key=key, status="PASS"))
            except Exception as err:
                failure = refusal(key, err)
                status.append(failure)
                errors.append(failure)
            (out/"candidate.json").write_bytes(encode(candidates))
            (out/"proof.json").write_bytes(encode(list(proofs.values())))
        if not errors:
            data = targets(group, ids, positions, nav, proofs)
            (out/"targets.csv").write_bytes(table(TARGET, data))
    except Exception as err:
        errors.append(refusal(group, err))
    result = "PASS" if not errors else ("STOP" if any(r["status"] == "STOP" for r in errors) else "UNKNOWN")
    summary = dict(key=group, status=result, representations=status, errors=errors,
                   searches=len(candidates), proofs=len(proofs))
    (out/"status.json").write_bytes(encode(summary))
    print(*group, result, len(candidates), len(proofs), errors)
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[result]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py INPUT NEW_OUTPUT")
    sys.exit(run(*map(Path, sys.argv[1:])))
