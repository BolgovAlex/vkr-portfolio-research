"""Сколько уникальных ключей получили хотя бы одну отдельную оценку"""

import csv
import json
import sys
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import series as s


def report():
    _, current, _ = next(s.tape.months([s.pairs.FIRST]))
    members = {r["ticker"] for r in current}
    before = s.tape.read(s.HERE.parent / "acceptance/output/months.csv")[:38]
    periods = s.sessions()
    gaps = {p: [] for p in combinations(("s03", *s.NAMES), 2)}
    months = []
    tickers = {}
    conflicts = []
    calendar_gaps = []
    for (a, e, values), ref in zip(s.monthly(periods), before, strict=True):
        known = {
            name: {t for t, row in values.items() if row[name]["value"] is not None}
            for name in ("s03", *s.NAMES)
        }
        if (a, e, len(values), len(known["s03"]), 0) != (
            ref["start"],
            ref["end"],
            int(ref["members"]),
            int(ref["s03"]),
            int(ref["snapshot"]),
        ):
            raise ValueError(f"{a} - расходится с R125")
        direct = known["fnspid"] | known["yahoo_long"]
        added = direct - known["s03"]
        if len(periods[a, e]) - 1 != 21:
            calendar_gaps.append(
                {
                    t
                    for t in (values.keys() & members) - direct
                    if values[t]["s03"]["reason"] == "NOT_21_SESSIONS"
                }
            )
        for t in sorted(direct):
            comp = values[t]["daily_comparison"]
            if comp["sign"] in ("CONFLICT", "ONE_ZERO"):
                conflicts.append(dict(ticker=t, end=e, new=t in added, **comp))
        months.append(
            dict(
                start=a,
                end=e,
                sessions=len(periods[a, e]) - 1,
                members=len(values),
                **{k: len(v) for k, v in known.items()},
                unique_daily=len(direct),
                already_known=len(direct) - len(added),
                new=len(added),
                new_in_first_members=len(added & members),
                unknown=len(values) - len(known["s03"]) - len(added),
            )
        )
        for t in sorted(direct):
            row = tickers.setdefault(t, {"daily": 0, "new": 0})
            row["daily"] += 1
            row["new"] += int(t in added)
            for (x, y), observations in gaps.items():
                if t in known[x] & known[y]:
                    observations.append((values[t][x]["value"], values[t][y]["value"]))
    diff = {}
    for (x, y), rows in gaps.items():
        diff[x + "_" + y] = {
            "common": len(rows),
            "max_abs_bps": max((abs(a - b) * 10000 for a, b in rows), default=None),
            "opposite_sign": sum(a * b < 0 for a, b in rows),
            "one_zero": sum((a == 0) != (b == 0) for a, b in rows),
        }
    recurring = set.intersection(*calendar_gaps)
    summary = {
        "first_members_calendar_gaps": {
            "months": len(calendar_gaps),
            "members_missing_every_time": len(recurring),
            "IBM_in_group": "IBM" in recurring,
        },
        "totals": {k: sum(r[k] for r in months) for k in list(months[0])[3:]},
        "months_gained": sum(r["new"] > 0 for r in months),
        "by_ticker": tickers,
        "comparisons": diff,
        "conflicts": conflicts,
    }
    return months, summary


if __name__ == "__main__":
    rows, summary = report()
    out = Path(sys.argv[1])
    with (out / "coverage.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    with (out / "summary.json").open("x", encoding="utf-8") as stream:
        print(
            json.dumps(summary, indent=2, sort_keys=True, allow_nan=False), file=stream
        )
