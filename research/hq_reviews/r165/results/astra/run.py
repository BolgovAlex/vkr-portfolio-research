"""Сводка и независимые проверки счетчиков на том же входе"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r165 import feed
from r165.results.astra.api import frontier
from r165.results.astra.report import section


def _multiple_edges(account, q):
    """Сколько разных порогов пройдено - один или хотя бы два"""
    edges = set()
    for z, w, k in zip(account["z"], account["w"], q, strict=True):
        top = w // z
        if top - k >= 2:
            return True
        if top > k:
            edges.add(top * z / w)
    return len(edges) >= 2


def _check(group, size, counts):
    accounts = [row["variants"][size] for row in group]
    arms = [r["plans"] for r in accounts]
    step = [p["STEP"] for p in arms]
    feed.require(
        counts["n"] == len(group)
        and counts["pending"] == sum(
            (1 + feed.F) * p["P"] > r["cash"] for p, r in zip(step, accounts, strict=True)
        )
        and counts["two_steps"] == sum(
            _multiple_edges(r, p["q"]) for p, r in zip(step, accounts, strict=True)
        ),
        "STOP: расхождение счетчиков",
    )
    for control in ("SAFE", "WAIT"):
        more = sum(p["STEP"]["invested"] > p[control]["invested"] for p in arms)
        feed.require(counts["more_" + control.lower()] == more, "STOP: сравнение номиналов")


def summarize(rows) -> dict:
    result = frontier(rows)
    coverage = {}
    for book in feed.BOOKS:
        matched = [r for r in rows if r["book"] == book]
        coverage[book] = {}
        for status in ("IDLE", "STOP", "EXIT", *feed.USABLE):
            group = [r for r in matched if r["status"] == status]
            coverage[book][status] = len(group)
            if status in feed.USABLE:
                for size, counts in result[book][status].items():
                    _check(group, size, counts)

    primary = [result[b]["FULL"]["V"] for b in ("H", "M")]
    hypothesis = "UNKNOWN"
    if all(c["n"] for c in primary):
        hypothesis = "SUPPORTED" if all(c["more_safe"] for c in primary) else "NOT_SUPPORTED"
    return dict(result=result, coverage=coverage, hypothesis=hypothesis)


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    report = summarize(rows)
    feed.require(
        all(sum(c.values()) == 106 for c in report["coverage"].values()),
        "STOP: покрытие",
    )
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(report).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
