"""Публичные входы. Календарь архива отделен от вымышленных сумм."""

import csv
import hashlib
import importlib.util
import sys
from itertools import groupby
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r102"
REF = HERE / "reference"
ROOT = HERE.parents[2]
spec = importlib.util.spec_from_file_location("r102_prepare", OLD / "prepare.py")
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
need = prior.need
rows = prior.rows


def emit(path, records):
    with path.open("x", encoding="utf-8", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(records)


def blocks(path):
    for date, block in groupby(rows(path), lambda r: r["signal"]):
        keys = {}
        for r in block:
            need(r["series"] not in keys, (date, "повтор серии"))
            keys[r["series"]] = r
        yield date, keys


def take(seq, date):
    stamp, block = next(seq, (None, None))
    need(stamp == date, (stamp, date))
    return block


def pset(block):
    flags = {k: prior.inspect(r) for k, r in block.items()}
    return {k for k, (_, eligible, _, bad) in flags.items() if eligible and not bad}


def compare(left, right):
    overlap = left.keys() & right.keys()
    for k in overlap:
        for field in (
            "signal",
            "history_close",
            "history_adj",
            "history_bars",
            "sources253",
            "conflict",
        ):
            need(left[k][field] == right[k][field], (k, field))
    return len(overlap)


def mature(rows_by_id, after, end, eligible):
    need(rows_by_id.keys() == after.keys(), "ключи исходов")
    good = set()
    for k, r in after.items():
        need(
            r["month_end"] == end and r["signal"] < r["next_session"] <= end,
            "даты исходов",
        )
        for field in (
            "close_next",
            "close_end",
            "adj_end",
            "same_source_end",
            "member_end",
        ):
            need(r[field] in {"0", "1"}, field)
        if k in eligible and r["adj_end"] == r["member_end"] == "1":
            good.add((k, rows_by_id[k]["spell"]))
    return good


def common(current, history):
    if len(history) < 61 or any(h is None for h in history[-61:-1]):
        return None
    return current.intersection(*history[-61:-1])


def panel():
    calendar = list(rows(REF / "calendar.csv"))
    old_calendar = {r["signal"]: r for r in rows(OLD / "reference/calendar.csv")}
    accepted = {r["signal"]: r for r in rows(OLD / "acceptance/output/months.csv")}
    signals = blocks(REF / "series.csv.gz")
    old = blocks(OLD / "reference/series.csv.gz")
    outcomes = blocks(REF / "after.csv.gz")
    dates = [r["signal"] for r in calendar]
    need(
        [d[:7] for d in dates]
        == [f"{y:04d}-{m:02d}" for y in range(1965, 2022) for m in range(1, 13)],
        "календарь",
    )
    history = []
    monthly = []
    for i, rec in enumerate(calendar):
        date = rec["signal"]
        need(rec["mask1990"] == str(int(rec["first253"] >= "1990-01-01")), date)
        if not rec["intervals"]:
            history.append(None)
            need(date < "1971-12", "нет состава на целевой дате")
            continue
        block = take(signals, date)
        need(len(block) == int(rec["intervals"]), date)
        p = pset(block)
        current = {(sym, block[sym]["spell"]) for sym in p}
        joint = common(current, history)
        if date >= "1996-01":
            other = take(old, date)
            need(len(other) == int(old_calendar[date]["intervals"]), ("R102", date))
            in_both = compare(block, other)
            old_p = pset(other)
        if date == dates[-1]:
            break
        end = dates[i + 1]
        if date >= "1971-12":
            full_mask = bool(
                i >= 61 and all(s["mask1990"] == "1" for s in calendar[i - 61 : i + 1])
            )
            prev = accepted.pop(date, None)
            if prev:
                need(
                    (len(other), len(old_p)) == (int(prev["rows"]), int(prev["p"])),
                    ("сводка R102", date),
                )
            comparable = bool(
                prev and date >= "2001-02" and full_mask and joint is not None
            )
            monthly.append(
                {
                    "signal": date,
                    "return_month": end[:7],
                    "rows": len(block),
                    "p": len(p),
                    "h60": len(joint) if joint is not None else "",
                    "full_mask": int(full_mask),
                    "r102_rows": len(other) if prev else "",
                    "r102_p": len(old_p) if prev else "",
                    "labels_both": in_both if prev else "",
                    "p_both": len(old_p & p) if prev else "",
                    "r102_h60": prev["h60"] if comparable else "",
                    "cut1996_h60": len(joint) if comparable else "",
                }
            )
        # Исход станет доступен для истории только на сигнале через два месяца
        history.append(mature(block, take(outcomes, date), end, p))
    need(len(monthly) == 600 and not accepted, "600 решений")
    for seq in (signals, old, outcomes):
        need(next(seq, None) is None, "лишняя дата")
    return monthly


def lesson():
    # Только искусственные данные, никаких цен, дат сделок или доходностей из архива
    history = ("UD", "UN", "NU", "DU", "DN", "ND")
    alternative = ("DU", "NU", "UN", "UD", "ND", "DN")
    signals = []
    later = []
    for i in range(300):
        month = f"{1997 + i // 12:04d}-{1 + i % 12:02d}"
        phase = i % 6
        signals.append(
            {
                "month": month,
                "h": history[phase],
                "b": alternative[phase],
                "mark_a": 1000,
                "mark_b": 2000,
            }
        )
        later.append(
            {
                "month": month,
                "price_a": 1000 + (0, 1, -1, 2, -2, 0, -1)[i % 7],
                "price_b": 2000 + (0, -1, 2, -2, 3, -3, 1, 0)[i % 8],
                "unit_a": 250000 if i % 12 in (6, 11) else 0,
                "unit_b": 100000 if i % 12 in (6, 11) else 0,
            }
        )
    return signals, later


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        need(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == sha, name)
    table = panel()
    prompts, prices = lesson()
    dest.mkdir()
    emit(dest / "coverage.csv", table)
    emit(dest / "test_signal.csv", prompts)
    emit(dest / "test_later.csv", prices)
    print("R103", len(table), sum(t["rows"] for t in table), sum(t["p"] for t in table))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
