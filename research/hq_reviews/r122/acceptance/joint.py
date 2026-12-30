"""Совместный расчет, затем сверка с сохраненными агрегатами и составом на сигналах"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portfolio as p


def check(ok, *info):
    if not ok:
        raise ValueError(f"STOP {info}")


def table(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})


def signalk(r):
    return r["year"], r["model"], r["signal"]


def verify(history):
    marks = {p.key(r): r for r in p.read(p.SHARED / "controls.csv")}
    signals = {signalk(r): {} for r in p.read(p.SHARED / "signals.csv")}
    positions = p.read(p.SHARED / "positions.csv")
    for r in positions:
        bag = signals[signalk(r)]
        check(r["issue"] not in bag, signalk(r))
        bag[r["issue"]] = int(r["position"])
    check((len(marks), len(signals), len(positions)) == (2280, 108, 1010), "контроли")
    daily = []
    missing = []
    moves = []
    by_book = []
    for records in history:
        first = records[0]
        check(first["nav"] == 100000 and not first["positions"], p.key(first))
        sent = filled = absent = unknown = 0
        fees = repriced = other = 0
        for s in records:
            k = p.key(s)
            m = marks.pop(k)
            check(
                s["stocks"] == Fraction(m["marked_positions_usd"])
                and s["nav"] == Fraction(m["nav_usd"]),
                k,
                "оценка",
            )
            check(s["residual"] == 0 and s["bridge_error"] == 0, k, "изменение")
            check(
                len(s["positions"]) == int(m["position_count"]) and not s["blockers"],
                k,
                "остатки",
            )
            check(sum(s["weights"].values()) * s["nav"] == s["stocks"], k, "веса")
            anchor = k in signals
            if anchor:
                check(s["positions"] == signals.pop(k), k, "состав на сигнале")
            rec = {x: s[x] for x in ("year", "model", "date")}
            n = Counter(r["status"] for r in s["orders"])
            sent += n["PENDING"]
            filled += n["RECORDED"]
            absent += n["NO_RECORD"]
            check(
                all(r["mark_match"] for r in s["orders"] if r["status"] == "RECORDED"),
                k,
                "цена",
            )
            fees += s["costs"]
            repriced += sum(s["repricing"].values())
            other += s["other"]
            if s["earned"] is None:
                unknown += 1
                for i in s["missing"]:
                    missing.append(
                        {
                            **rec,
                            "issue": i,
                            "prior": s["prior"][i],
                            "known_earned": s["known_earned"],
                            "other": s["other"],
                        }
                    )
            else:
                check(s["other"] == s["earned"], k, "поток и начисление")
            daily.append(
                {
                    **rec,
                    "signal": int(anchor),
                    "positions": len(s["positions"]),
                    "recorded": n["RECORDED"],
                    "no_record": n["NO_RECORD"],
                    **{
                        x: s[x]
                        for x in (
                            "stocks",
                            "cash",
                            "pending",
                            "rights",
                            "nav",
                            "gain",
                            "costs",
                            "other",
                            "earned",
                            "residual",
                        )
                    },
                }
            )
            for i in sorted(s["positions"].keys() | s["prior"].keys(), key=int):
                if s["positions"].get(i, 0) != s["prior"].get(i, 0):
                    moves.append(
                        {
                            **rec,
                            "issue": i,
                            "prior": s["prior"].get(i, 0),
                            "closing": s["positions"].get(i, 0),
                            "value": s["values"].get(i, 0),
                            "weight": s["weights"].get(i, 0),
                        }
                    )
        check(
            repriced - fees + other == s["nav"] - first["nav"]
            and sent == filled + absent,
            k,
            "период",
        )
        by_book.append(
            {
                "year": s["year"],
                "model": s["model"],
                "days": len(records),
                "orders": sent,
                "filled": filled,
                "without_record": absent,
                "unknown_earned_days": unknown,
                "repricing": repriced,
                "costs": fees,
                "other": other,
                "ending_nav": s["nav"],
            }
        )
    check(not marks and not signals, "календарь")
    return daily, missing, moves, by_book


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    p.byte_index(p.SHARED, out / "index.tmp")
    check((out / "index.tmp").read_bytes() == p.INDEX.read_bytes(), "индекс")
    (out / "index.tmp").unlink()
    books = [
        p.history(p.inputs(y, m, y + "-12-31"))
        for y in ("2019", "2020", "2021")
        for m in "HBM"
    ]
    daily, missing, moves, by_book = verify(books)
    table(out, "daily", daily)
    table(out, "missing", missing)
    table(out, "movements", moves)
    table(out, "books", by_book)
    totals = {
        c: sum(r[c] for r in by_book)
        for c in ("days", "orders", "filled", "without_record", "unknown_earned_days")
    }
    check(
        (totals["orders"], totals["filled"], totals["without_record"])
        == (1412, 1387, 25),
        "объем журнала",
    )
    totals.update(
        signals=sum(r["signal"] for r in daily),
        changes=len(moves),
        missing_claims=len(missing),
        issues_days_missing=len({(r["issue"], r["date"]) for r in missing}),
    )
    (out / "summary.json").write_text(
        json.dumps(totals, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(totals)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
