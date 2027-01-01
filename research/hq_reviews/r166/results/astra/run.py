"""Применение критерия к остановкам R165 и проверка по прямым отказам"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r166 import feed
from r166.results.astra.api import bounds
from r166.results.astra.report import section


def _primary(group, table):
    """Непосредственный подсчет прибавки на тех же сигналах и той же заявке"""
    extra_actions = extra_buys = 0
    dates = {mode: set() for mode in feed.MODES}
    for row in group:
        p = row["plans"][feed.PRIMARY]
        admitted = {
            mode: not feed.failures(row, p, mode, feed.PRIMARY)
            for mode in feed.MODES
        }
        feed.require(not admitted["TARGET"] or admitted["LIMIT"], "STOP - допуск только TARGET")
        for mode in feed.MODES:
            if admitted[mode] and p["action"]:
                dates[mode].add(row["day"])
        if admitted["LIMIT"] and not admitted["TARGET"]:
            extra_actions += int(p["action"])
            extra_buys += int(p["P"] > 0)

    target, limit = (table[mode][str(feed.PRIMARY)] for mode in ("TARGET", "LIMIT"))
    feed.require(
        extra_actions == limit["actions"] - target["actions"]
        and extra_buys == limit["buys"] - target["buys"]
        and len(dates["TARGET"]) == target["actions"]
        and len(dates["LIMIT"]) == limit["actions"],
        "STOP - расхождение при проверке основного результата",
    )
    return dict(
        extra_actions=extra_actions,
        extra_buys=extra_buys,
        action_dates={mode: len(days) for mode, days in dates.items()},
    )


def summarize(rows) -> dict:
    result = bounds(rows)
    primary = {}
    for book, table in result.items():
        group = [r for r in rows if r["book"] == book]
        primary[book] = _primary(group, table)
    verdict = "UNKNOWN"
    if all(result[b]["TARGET"][str(feed.PRIMARY)]["n"] for b in ("H", "M")):
        positive = all(primary[b]["extra_actions"] > 0 for b in ("H", "M"))
        verdict = "SUPPORTED" if positive else "NOT_SUPPORTED"
    return dict(result=result, primary=primary, hypothesis=verdict)


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    report = summarize(rows)
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(report).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
