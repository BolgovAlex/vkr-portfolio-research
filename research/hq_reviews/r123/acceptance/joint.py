"""Внести подтвержденные условия, сверить результат с прежним счетом за каждый день"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portfolio as p

read = p.archive.read
evidence = p.load("admission", p.RESULTS / "astra/api.py")
WORK = ("sol_1", "sol_3", "sol_4")


def check(ok, where):
    if not ok:
        raise ValueError(f"STOP {where}")


def put(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def resolve():
    cases = [r for r in read(p.ROOT / "shared/cases.csv") if r["assignment"] in WORK]
    findings = []
    sources = []
    for role in WORK:
        base = p.RESULTS / role / "output"
        items = read(base / "findings.csv")
        keys = {p.event(r) for r in cases if r["assignment"] == role}
        check(len(keys) == 3 and {p.event(r) for r in items} == keys, role)
        findings.extend(items)
        sources.extend(read(base / "sources.csv"))
    results = evidence.resolve(cases, findings, sources)
    by_key = {p.event(r): r for r in cases}
    check(
        len(results) == len(by_key) == 9 and ("2020-10-08", "3") not in by_key,
        "очередь",
    )
    return [
        {
            **r,
            "symbol": by_key[p.event(r)]["symbol"],
            "pay_hint": by_key[p.event(r)]["pay_hint"],
        }
        for r in results
    ]


def write_events(rows, out):
    index = []
    for r in rows:
        day, issue = p.event(r)
        raw = (
            json.dumps(r, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
        ).encode()
        (out / f"event-{day}-{issue}.json").write_bytes(raw)
        index.append({"date": day, "issue": issue, "sha256": sha256(raw).hexdigest()})
    put(out, "events", index)
    put(out, "decisions", rows)


def compare(s, t):
    dynamic = {
        "due",
        "claims",
        "known_earned",
        "earned",
        "missing",
        "nominal",
        "evidence",
    }
    check(
        {k: v for k, v in s.items() if k not in dynamic}
        == {k: v for k, v in t.items() if k not in dynamic},
        p.archive.key(s),
    )
    if t["earned"] is not None:
        check(t["earned"] == t["other"], ("отдельная сверка", p.archive.key(t)))
    if s["earned"] is not None:
        check(
            s["claims"] == t["claims"] and s["due"] == t["due"],
            "изменены известные условия",
        )


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    decisions = resolve()
    write_events(decisions, out)
    totals = []
    affected = []
    daily = []
    old_claims = read(p.ROOT / "shared/claims.csv")
    for year in ("2019", "2020", "2021"):
        for model in "HBM":
            data = p.archive.inputs(year, model, year + "-12-31")
            old, claims = p.recalculate(data, {})
            queue = p.accepted({r["date"] for r in data["calendar"]}, out)
            new, revised = p.recalculate(data, queue)
            check(len(claims) == len(revised), "изменено число прав")
            expected = [
                r for r in old_claims if (r["year"], r["model"]) == (year, model)
            ]
            check(
                [{k: v for k, v in r.items() if k != "corrected"} for r in expected]
                == claims,
                "первичные суммы",
            )
            for s, t in zip(old, new, strict=True):
                compare(s, t)
                row = {"year": year, "model": model, "date": t["date"]}
                for i in s["missing"]:
                    event = t["evidence"].get(i, {})
                    affected.append(
                        {
                            **row,
                            "issue": i,
                            "prior": s["prior"][i],
                            "before": "UNKNOWN",
                            "after": p.ledger.cell(t["claims"][i]),
                            "due": t["due"][i] or "UNKNOWN",
                            "link": event.get("match", "NOT_REOPENED"),
                            "refs": event.get("refs", "UNKNOWN"),
                        }
                    )
                daily.append(
                    {
                        **row,
                        "nav": t["nav"],
                        "other": t["other"],
                        "before": p.ledger.cell(s["earned"]),
                        "after": p.ledger.cell(t["earned"]),
                        **t["nominal"],
                    }
                )
            a, b = old[-1]["nominal"], new[-1]["nominal"]
            totals.append(
                {
                    "year": year,
                    "model": model,
                    "unknown_before": a["unknown_amounts"],
                    "unknown_after": b["unknown_amounts"],
                    "new_known": Fraction(b["known_open"]) - Fraction(a["known_open"]),
                    "total_known": b["known_open"],
                    "total": b["open_total"],
                    "known_due": b["known_due"],
                    "due": b["due_total"],
                }
            )
    check(len(daily) == 2280 and len(affected) == 22, "объем проверки")
    put(out, "affected", affected)
    put(out, "daily", daily)
    put(out, "books", totals)
    summary = {
        "events": dict(Counter(r["match"] for r in decisions)),
        "claims": dict(Counter(r["link"] for r in affected)),
        "days": len(daily),
        "earned_known_before": sum(r["before"] != "UNKNOWN" for r in daily),
        "earned_known_after": sum(r["after"] != "UNKNOWN" for r in daily),
        "complete_books": sum(r["unknown_after"] == "0" for r in totals),
    }
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(summary)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
