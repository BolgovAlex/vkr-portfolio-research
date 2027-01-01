"""Проверка двух этапов без чтения последующей оценки"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r164 import feed
from r164.results.astra.api import scale
from r164.results.astra.report import section


def _balance(e, p, s):
    f = feed.FEE
    for z in (0.0, s):
        capital = 1 - f * (p["P"] + p["S"]) - z * p["D"]
        cash = e["cash"] - p["first"] + p["L"] - (1 + z) * p["D"]
        feed.require(p["first"] <= e["cash"] + feed.EPS and cash >= -feed.EPS,
                     "STOP оплата")
        feed.require(abs(capital - (p["A"] + (s - z) * p["D"])) <= 1e-12
                     and abs(cash - (capital - p["stock"])) <= 1e-12,
                     "STOP остаток")
        feed.require(abs(p["stock"] - p["A"] * e["W"]) <= 1e-12
                     and p["stock"] <= capital * e["W"] + feed.EPS
                     and p["top"] <= 0.1 * capital + feed.EPS, "STOP доли")


def _check_gap(gap, excess, w, s):
    # Проверка по наклонам денежного уравнения на всем отрезке
    low = 1 - feed.FEE * w
    high = 1 + (feed.FEE + s * (1 + feed.FEE)) * w
    feed.require(low * gap <= excess + 1e-12 and high * gap >= excess - 1e-12,
                 "STOP порядок масштабов")


def _verify(entries, bp, counters):
    s = bp / 10000
    same = same_full = two = two_same = two_full = 0
    for e in entries:
        full = e["plans"][0]["split"]
        split = e["plans"][bp]["split"]
        wait = e["plans"][bp]["wait"]
        _balance(e, split, s)
        _balance(e, wait, s)
        _check_gap(full["A"] - split["A"], s * full["D"], e["W"], s)
        _check_gap(split["A"] - wait["A"], s * e["cash"] if e["delayed"] else 0,
                   e["W"], s)
        equal_wait = abs(split["A"] - wait["A"]) <= feed.EPS
        equal_full = abs(split["A"] - full["A"]) <= feed.EPS
        same += int(equal_wait)
        same_full += int(equal_full)
        if not e["delayed"]:
            feed.require(equal_wait and equal_full and split["D"] <= feed.EPS,
                         "STOP без переноса")
        if min(split["first"], split["D"]) > feed.EPS:
            two += 1
            two_same += int(equal_wait)
            two_full += int(equal_full)
    feed.require(same + counters["larger"] == len(entries) and counters["smaller"] == 0,
                 "STOP сравнение с WAIT")
    feed.require(two == counters["both"] and same_full == counters["full_equal"],
                 "STOP счетчики")
    return dict(wait_equal=two_same, full_equal=two_full)


def main(root, out, data):
    feed.require(Path(__file__).resolve().parents[5] == root.resolve(), "STOP корень")
    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(Path(data))
        result = scale(rows)
        two_parts = {}
        for book in feed.BOOKS:
            entries = [r["books"][book] for r in rows]
            two_parts[book] = {
                str(bp): _verify(entries, bp, result[book][str(bp)]) for bp in feed.BPS
            }
        report = dict(result=result, two_parts=two_parts)
        page = section(report)
    except (ValueError, OSError) as exc:
        status = "UNKNOWN" if "UNKNOWN" in str(exc) else "STOP"
        report = dict(result=None, status=status)
        page = f"### {status}\n\nПолная проверка не подтверждена"
    (out / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(page.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
