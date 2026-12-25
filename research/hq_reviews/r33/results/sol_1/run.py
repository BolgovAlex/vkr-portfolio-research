"""Авторская сборка Sol 1 на участке удержания февраля"""

import argparse
import json
from pathlib import Path
import platform
import sys


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r33.results.sol_1"

from . import controls
from .sources import FIRST, LAST, R32_SOL, Inputs, digest, require


def report(out, **fields):
    details = dict(python=platform.python_version(), search="NOT_RUN", annual="NOT_RUN",
                   executions="NOT_RUN", new_submissions=0, authorization="NOT_GRANTED", **fields)
    (out/"report.json").write_text(json.dumps(details, ensure_ascii=False, indent=2, sort_keys=True)+"\n", encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    phase = "inputs"
    limits = []
    inputs = None
    try:
        inputs = Inputs(root)
        (out/"issues.csv").write_bytes(inputs.read(f"{R32_SOL}/output/issues.csv"))
        books = controls.openings(inputs)
        phase = "limits"
        limits.extend(controls.limits(inputs, books))
        require(len(limits) == 57 and len({(r["model"], r["date"]) for r in limits}) == 57,
                ("results",), "неполный расчет трех книг по датам")
        (out/"limits.csv").write_bytes(inputs.r29.table(limits, controls.LIMIT_FIELDS))
        phase = "intake"
        cases = list(controls.intake_examples(inputs))
        (out/"intake.csv").write_bytes(inputs.r29.table(cases, controls.INTAKE_FIELDS))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, AssertionError, ImportError) as error:
        issue = getattr(error, "issue", {})
        status = issue.get("status", getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"))
        key = list(map(str, getattr(error, "key", ())))
        reason = issue.get("reason", getattr(error, "strerror", str(error)))
        if inputs is not None and limits and not (out/"limits.csv").exists():
            (out/"limits.csv").write_bytes(inputs.r29.table(limits, controls.LIMIT_FIELDS))
        report(out, status=status, phase=phase, key=key, reason=reason,
               last_accepted_date=getattr(error, "last_accepted_date", ""))
        print(status, phase, "/".join(key), reason, file=sys.stderr)
        return 2
    checks = {name: digest((out/name).read_bytes()) for name in sorted(p.name for p in out.iterdir())}
    end = {r["model"]: dict(nav_80_usd=r["nav_80_usd"], nav_10_usd=r["nav_10_usd"], min_nav_usd=r["min_nav_usd"],
                           tightest_security_ids=json.loads(r["tightest_security_ids"]))
           for r in limits if r["date"] == LAST}
    report(out, status="PASS", revision=inputs.notes["revision"], first=FIRST, through=LAST, books=len(books),
           limits_rows=len(limits), closing_limits=end, intake_scope="SYNTHETIC_ISOLATED",
           intake={status:sum(r["status"] == status for r in cases) for status in ("PASS", "STOP", "UNKNOWN")},
           outputs_sha256=checks)
    with (out/"commitments.sha256").open("x", encoding="utf-8") as file:
        for name in sorted((*checks, "report.json")):
            file.write(f"{digest((out/name).read_bytes())}  {name}\n")
    print(f"PASS {len(limits)} порогов NAV, {len(cases)} проверок входа")
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raise SystemExit(run(args.root.resolve(), args.out.resolve()))
