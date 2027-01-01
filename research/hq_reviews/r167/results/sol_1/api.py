"""Последовательность допуска к оплате на равных начальных долях"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r167 import feed


OK_FIELDS = ("separate_ok", "pool_ok", "lock_ok", "net_ok")
FIRST_PASS = ("separate_ok", "pool_only", "current_only", "past_only", "failed")
GRID_FIELDS = (*OK_FIELDS, *FIRST_PASS[1:])
DETAIL = (
    "only_first_short", "only_second_short", "both_short", "one_short_pool_fails",
    "current_both_short", "past_without_cross",
)


def _summaries(rows, *, detail=False):
    result = {
        pair: dict(n=0, crossed=0, active_crossed=0,
                   grid={str(pct): dict.fromkeys(GRID_FIELDS, 0) for pct in feed.GRID})
        for pair in feed.PAIRS
    }
    diagnostics = {
        pair: {str(pct): dict.fromkeys(DETAIL, 0) for pct in feed.GRID} for pair in feed.PAIRS
    } if detail else {}

    for row in rows:
        for pair, totals in result.items():
            a, b = (row["books"][book] for book in pair)
            p = row["pairs"][pair]
            crossed = p["X"] > feed.EPS
            totals["n"] += 1
            totals["crossed"] += crossed
            totals["active_crossed"] += crossed and bool(row["ready"])
            for pct in feed.GRID:
                rho = feed.Q(pct, 100)
                gaps = feed.gaps(a, b, p, rho)
                a_need, b_need = (feed.need(v["P"], v["S"], v["C"], rho) for v in (a, b))
                feed.require(gaps["POOL"] == (a_need + b_need) / 2, "Равные начальные доли")
                funded = tuple(gaps[mode] <= feed.EPS for mode in feed.MODES)
                first = next((i for i, ok in enumerate(funded) if ok), len(funded))
                counts = totals["grid"][str(pct)]
                for field, ok in zip(OK_FIELDS, funded, strict=True):
                    counts[field] += ok
                if first:
                    counts[FIRST_PASS[first]] += 1

                if detail:
                    extra = diagnostics[pair][str(pct)]
                    left, right = a_need > feed.EPS, b_need > feed.EPS
                    extra["only_first_short"] += left and not right
                    extra["only_second_short"] += right and not left
                    extra["both_short"] += left and right
                    extra["one_short_pool_fails"] += left != right and not funded[1]
                    extra["current_both_short"] += left and right and first == 2
                    extra["past_without_cross"] += p["X"] == 0 and first == 3

    for totals in result.values():
        for counts in totals["grid"].values():
            feed.require(
                sum(counts[field] for field in FIRST_PASS) == totals["n"]
                and counts["pool_ok"] == counts["separate_ok"] + counts["pool_only"]
                and counts["lock_ok"] == counts["pool_ok"] + counts["current_only"]
                and counts["net_ok"] == counts["lock_ok"] + counts["past_only"],
                "Разбиение месяцев по первому допуску",
            )
    return result, diagnostics


def funding(rows):
    """Вернуть согласованные счетчики финансирования для трех пар"""
    return _summaries(rows)[0]
