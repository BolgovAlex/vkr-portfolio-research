"""После проверки R30 вычислить только размер и SHA-256 таблицы количеств"""
import csv
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sys


def kelly():
    sys.path.insert(0, str(Path("code").resolve()))
    from common import TARGET, read_json, table
    from proof import targets
    from scenarios import load

    key, ids, positions, nav, _, _ = load(Path("input"))
    checked = {}
    for item in read_json(Path("proofs/proof.json")):
        checked[item["interp"], item["current"]] = dict(
            face=item["face"],
            x=[[Fraction(x) for x in pair] for pair in item["x"]],
            hold_margin=[Fraction(x) if x is not None else None for x in item["hold_margin"]])
    rows = targets(key, ids, positions, nav, checked)
    return len(rows), table(TARGET, rows)


def markowitz(seal):
    sys.path.insert(0, str(Path.cwd()))
    import worker
    account, cases, _ = worker.admit(worker.seal_for(seal)["packet"])
    from proof import TARGETS
    Path("certificates.json").write_bytes(Path("proofs/certificates.json").read_bytes())
    rows = worker.verify_faces(account, cases)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(TARGETS)
    writer.writerows(rows)
    return len(rows), buf.getvalue().encode()


if __name__ == "__main__":
    try:
        n, raw = markowitz(sys.argv[2]) if sys.argv[1] == "M" else kelly()
        print(json.dumps(dict(status="PASS", size=n, targets_sha256=sha256(raw).hexdigest())))
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError) as exc:
        issue = getattr(exc, "body", getattr(exc, "issue", {}))
        print(json.dumps(dict(status=issue.get("status", "STOP"), reason=issue.get("reason", "quantity check"))))
