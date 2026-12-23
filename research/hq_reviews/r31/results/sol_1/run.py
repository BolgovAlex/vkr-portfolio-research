"""Авторская сборка проверок Sol 1 R31"""

import argparse
import json
from pathlib import Path
import platform
import sys


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r31.results.sol_1"

from . import cases, lots
from .samples import Samples
from .sources import R30_SOL, Inputs, digest


def report(out, **fields):
    details = dict(python=platform.python_version(), search="NOT_RUN", annual="NOT_RUN",
                   executions="NOT_RUN", execution_prices="NOT_READ", authorization="NOT_GRANTED", **fields)
    (out/"report.json").write_text(json.dumps(details, ensure_ascii=False, indent=2, sort_keys=True)+"\n", encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    phase = "inputs"
    try:
        inputs = Inputs(root)
        (out/"issues.csv").write_bytes(inputs.read(f"{R30_SOL}/output/issues.csv"))
        samples = Samples(inputs)
        phase = "handoff"
        commands = list(cases.examples(samples))
        (out/"cases.csv").write_bytes(samples.api.table(commands, cases.CASE_FIELDS))
        phase = "lots"
        bounds, cash, summary = lots.analyze(samples)
        manufactured, synthetic_cash = lots.artificial(samples)
        (out/"lots.csv").write_bytes(samples.api.table(bounds+manufactured, lots.LOT_FIELDS))
        (out/"cash.csv").write_bytes(samples.api.table(cash+synthetic_cash, lots.CASH_FIELDS))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, AssertionError, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        key = list(map(str, getattr(error, "key", ())))
        reason = getattr(error, "strerror", str(error))
        report(out, status=status, phase=phase, key=key, reason=reason,
               last_accepted_date=getattr(error, "last_accepted_date", ""))
        print(status, phase, "/".join(key), reason, file=sys.stderr)
        return 2
    checks = {name: digest((out/name).read_bytes()) for name in sorted(p.name for p in out.iterdir())}
    report(out, status="PASS", revision=inputs.notes["revision"], own_submissions=0,
           cases=len(commands), lots=summary, outputs_sha256=checks)
    with (out/"commitments.sha256").open("x", encoding="utf-8") as file:
        for name in sorted((*checks, "report.json")):
            file.write(f"{digest((out/name).read_bytes())}  {name}\n")
    print(f"PASS {len(commands)} проверок передачи, {len(bounds)} январских лотов")
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raise SystemExit(run(args.root.resolve(), args.out.resolve()))
