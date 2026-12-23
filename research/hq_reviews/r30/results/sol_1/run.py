"""Сборка квитанций подачи Sol 1 на разрешенных входах"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r30.results.sol_1"

from . import cases, controls
from .sources import Inputs, SOL1


def report(out, **fields):
    details = dict(python=platform.python_version(), search="NOT_RUN", annual="NOT_RUN",
                   executions="NOT_RUN", execution_prices="NOT_READ", **fields)
    (out/"report.json").write_text(json.dumps(details, ensure_ascii=False, indent=2, sort_keys=True)+"\n", encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    phase = "inputs"
    try:
        inputs = Inputs(root)
        (out/"issues.csv").write_bytes(inputs.read(f"{SOL1}/output/issues.csv"))
        fixtures = controls.Fixtures(inputs)
        phase = "archive"
        receipts = controls.archive(fixtures)
        (out/"packets.csv").write_bytes(fixtures.api.table(receipts, controls.RECEIPTS))
        phase = "synthetic"
        synthetic = list(cases.examples(fixtures))
        (out/"cases.csv").write_bytes(fixtures.api.table(synthetic, cases.CASE_FIELDS))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, AssertionError, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        key = list(map(str, getattr(error, "key", ())))
        reason = getattr(error, "strerror", str(error))
        report(out, status=status, phase=phase, key=key, reason=reason,
               last_accepted_date=getattr(error, "last_accepted_date", ""))
        print(status, phase, "/".join(key), reason, file=sys.stderr)
        return 2
    checks = {name: sha256((out/name).read_bytes()).hexdigest() for name in sorted(p.name for p in out.iterdir())}
    report(out, status="PASS", revision=inputs.notes["revision"], packets=len(receipts),
           orders=sum(r["order_count"] for r in receipts), positions=sum(r["positions"] for r in receipts),
           zero_positions=sum(r["zero_positions"] for r in receipts),
           different_inventory_hashes=sum(r["ledger_sha256"] != r["bound_sha256"] for r in receipts),
           synthetic_cases=len(synthetic), outputs_sha256=checks)
    with (out/"commitments.sha256").open("x", encoding="utf-8") as file:
        for name in sorted((*checks, "report.json")):
            file.write(f"{sha256((out/name).read_bytes()).hexdigest()}  {name}\n")
    print(f"PASS {len(receipts)} пакетов, {sum(r['order_count'] for r in receipts)} подачи, {len(synthetic)} искусственных проверок")
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raise SystemExit(run(args.root.resolve(), args.out.resolve()))
