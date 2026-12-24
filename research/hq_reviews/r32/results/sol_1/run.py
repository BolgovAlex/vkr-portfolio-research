"""Авторская сборка приема шести передач R32"""

import argparse
import json
from pathlib import Path
import platform
import sys


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r32.results.sol_1"

from . import cases, controls
from .fixtures import Fixtures
from .sources import R31_SOL, Inputs, digest


def report(out, **fields):
    details = dict(python=platform.python_version(), search="NOT_RUN", annual="NOT_RUN", executions="NOT_RUN",
                   execution_prices="NOT_READ", authorization="NOT_GRANTED", **fields)
    (out/"report.json").write_text(json.dumps(details, ensure_ascii=False, indent=2, sort_keys=True)+"\n", encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    phase = "inputs"
    try:
        inputs = Inputs(root)
        (out/"issues.csv").write_bytes(inputs.read(f"{R31_SOL}/output/issues.csv"))
        fixtures = Fixtures(inputs)
        requests = [fixtures.request(i) for i in range(1,7)]
        phase = "receipts"
        accepted = controls.archive(fixtures, requests)
        (out/"receipts.csv").write_bytes(fixtures.api.table(accepted, controls.RECEIPTS))
        phase = "cases"
        rejected = list(cases.examples(fixtures, requests))
        (out/"cases.csv").write_bytes(fixtures.api.table(rejected, cases.CASE_FIELDS))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, AssertionError, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        key = list(map(str, getattr(error, "key", ())))
        reason = getattr(error, "strerror", str(error))
        report(out, status=status, phase=phase, key=key, reason=reason,
               last_accepted_date=getattr(error, "last_accepted_date", ""))
        print(status, phase, "/".join(key), reason, file=sys.stderr)
        return 2
    checks = {name: digest((out/name).read_bytes()) for name in sorted(p.name for p in out.iterdir())}
    report(out, status="PASS", revision=inputs.notes["revision"], deliveries=len(accepted),
           quantities=sum(r["quantities"] for r in accepted), nonzero=sum(r["nonzero"] for r in accepted),
           certificates=sum(r["certificates"] for r in accepted),
           source_stops=sum(r["source_sol1_status"] == "STOP" for r in accepted),
           refusals={status:sum(r["status"] == status for r in rejected) for status in ("STOP", "UNKNOWN")},
           new_submissions=0, outputs_sha256=checks)
    with (out/"commitments.sha256").open("x", encoding="utf-8") as file:
        for name in sorted((*checks, "report.json")):
            file.write(f"{digest((out/name).read_bytes())}  {name}\n")
    print(f"PASS {len(accepted)} передач, {sum(r['quantities'] for r in accepted)} строк, {len(rejected)} отказов")
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raise SystemExit(run(args.root.resolve(), args.out.resolve()))
