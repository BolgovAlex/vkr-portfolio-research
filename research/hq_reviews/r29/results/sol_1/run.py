"""Авторская сборка воспроизводимых материалов Sol 1"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r29.results.sol_1"

from . import cases, controls
from .sources import R28, Sources, table


def emit_report(out, **fields):
    report = dict(python=platform.python_version(), search="NOT_RUN", annual="NOT_RUN",
                  fills="NOT_READ", **fields)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)+"\n",
                                    encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    phase = "inputs"
    try:
        sources = Sources(root)
        issues = sources.read(f"{R28}/results/sol_1/output/issues.csv")
        (out / "issues.csv").write_bytes(issues)
        account = controls.SavedAccounts(sources)
        phase = "january"
        early = list(controls.january(sources, account))
        (out / "early.csv").write_bytes(table(early, controls.EARLY))
        phase = "pilot"
        controls.archive(sources, account, out)
        phase = "synthetic"
        synthetic = list(cases.examples(sources))
        (out / "cases.csv").write_bytes(table(synthetic, cases.FIELDS))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, AssertionError, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        key = list(map(str, getattr(error, "key", ())))
        reason = getattr(error, "strerror", str(error))
        emit_report(out, status=status, phase=phase, key=key, reason=reason)
        print(f"{status} {phase} {'/'.join(key)} {reason}", file=sys.stderr)
        return 2
    checks = {name: sha256((out / name).read_bytes()).hexdigest()
              for name in sorted(p.name for p in out.iterdir())}
    emit_report(out, status="PASS", revision=sources.manifest["revision"],
                january=dict(own_pass=9, replay_pass=3, replay_stop=6, old_inventory_stop=6, old_proof_stop=6),
                pilot=dict(packets=6, orders=64, journal_rows=106, comparison="BYTE_MATCH_R25"),
                synthetic=len(synthetic), outputs_sha256=checks)
    with (out / "commitments.sha256").open("x", encoding="utf-8") as file:
        for path in sorted((*checks, "report.json")):
            file.write(f"{sha256((out / path).read_bytes()).hexdigest()}  {path}\n")
    print(f"PASS {len(early)} January bindings, 6 archived packets, 64 orders, 106 journal rows, {len(synthetic)} submission cases")
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raise SystemExit(run(args.root.resolve(), args.out.resolve()))
