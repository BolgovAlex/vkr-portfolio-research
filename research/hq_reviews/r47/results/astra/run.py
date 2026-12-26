"""R47 Astra. Запуск из корня репозитория в новую папку"""

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from capital import capital_tables
from sensitivity import assignments, daily_tables
from source import METRICS, SCOPE, prepare, read, require


def calculate(archive):
    codes = assignments(archive.events)
    require(len(codes) == 108 and sum("O" not in s for s in codes) == 8, "assignments")
    events = [dict(position=j, security_id=e.security, ex=e.ex, payment_in_window=e.due,
                   choices="KDO" if e.due else "KO",
                   cash_by_reserve=int(bool(e.due and e.due <= archive.signal and any(e.amounts.values()))))
              for j, e in enumerate(archive.events, 1)]
    tables = {"events": events, **capital_tables(archive, codes), **daily_tables(archive, codes)}
    stability = []
    for metric in METRICS:
        for k in range(6):
            rows = [r for r in tables["sensitivity"] if r["metric"] == metric and r["budget"] == k]
            changes = sorted({r["date"] for r in rows if r["status"] != "STABLE"})
            counts = {s.lower(): sum(r["status"] == s for r in rows)
                      for s in ("STABLE", "REVERSAL", "TIE_REACHED", "TIE_BROKEN")}
            stability.append(dict(metric=metric, budget=k, states=sum(5 - s.count("K") <= k for s in codes),
                                  **counts, stable_dates=len(archive.days) - len(changes),
                                  changed_dates="|".join(changes)))
    tables["stability"] = stability
    return tables


def run(root, out):
    tables = calculate(prepare(read(root)))
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(**row, scope=SCOPE))
    result = dict(scope=SCOPE, market="US", start_usd="100000", end="2020-02-03",
                  rows={name: len(rows) for name, rows in tables.items()},
                  fixed_orders=67, scenarios_delays=8, scenarios_total=108, closes=22,
                  funding_only=True, posting=False, policy="STRICT", submission="STOP", transition="STOP",
                  authorization="NOT_GRANTED", slots_not_granted=72, new_observations=0, S09_M2="STOP",
                  coverage="UNKNOWN", vintage="UNKNOWN", actual_credit="UNKNOWN",
                  actual_available="UNKNOWN", annual_M_risk="UNKNOWN")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
              for p in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    root, destination = map(Path, sys.argv[1:])
    run(root, destination)
