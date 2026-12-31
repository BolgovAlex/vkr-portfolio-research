"""Публикация вкладов состава по неизменным счетам R142"""

import argparse
import csv
import json
import sys
from math import fsum, isfinite
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r142 import feed
from r142.results.sol_4.api import DIRECTION, PRESENCE, _series, _signed
from r142.results.sol_4.publication import release_totals
from r142.results.sol_4.report import section

COLUMNS = ("pair", "metric", "support_months", "sign", "status", "pp")
REASONS = {
    "Горизонт": "HISTORY_SCOPE", "Ключ окна": "CALENDAR_MISMATCH",
    "Потеря окна": "WINDOW_MISMATCH", "Разность ES": "ES_BRIDGE",
    "Множитель месяца": "MONTH_MULTIPLIER", "Связь окна и месяцев": "WINDOW_BRIDGE",
    "Подстановка по положительной позиции": "MISSING_HELD_OUTCOME",
    "NONFINITE_SELECTION": "NONFINITE_SELECTION", "SELECTION_BRIDGE": "SELECTION_BRIDGE",
    "PAIR_SCOPE": "PAIR_SCOPE",
}


def verify(case, series, signed):
    # Другой порядок суммирования без группировки по составу и знакам
    direct = fsum(
        k * fsum((b - a) * (r - m["m"]) for a, b, r in zip(m["a"], m["b"], m["r"], strict=True))
        for m, k in zip(case["months"], case["k"], strict=True)
    )
    by_presence = fsum(signed[name] for name in PRESENCE)
    by_direction = fsum(signed[name] for name in DIRECTION)
    exposure = fsum(
        k * (fsum(m["b"]) - fsum(m["a"])) * m["m"]
        for m, k in zip(case["months"], case["k"], strict=True)
    )
    fees = fsum(k * (m["fx"] - m["fy"]) for m, k in zip(case["months"], case["k"], strict=True))
    gap = feed.average(case["x"], case["wx"]) - feed.average(case["y"], case["wy"])
    residuals = (
        by_presence - direct, by_direction - direct, fsum(series["total"]) - direct,
        fsum((exposure, direct, fees, -gap)),
    )
    if any(not isfinite(x) or abs(x) > feed.CHECK for x in residuals):
        raise ValueError("SELECTION_BRIDGE")


def analyze(panel):
    cases = panel["cases"]
    ordered = tuple("-".join(pair) for pair in feed.PAIRS)
    if set(cases) != set(ordered):
        raise ValueError("PAIR_SCOPE")
    series_by_pair = {}
    leaders = {}
    for pair in ordered:
        case = cases[pair]
        series = _series(case)
        signed = _signed(series)
        verify(case, series, signed)
        x, y = (abs(signed[g]) for g in DIRECTION)
        leaders[pair] = "more_x" if x > y else ("more_y" if y > x else "tie")
        series_by_pair[pair] = series
    return release_totals(series_by_pair), leaders


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="Корень копии")
    parser.add_argument("output", type=Path, help="Новый каталог вне копии")
    parser.add_argument("data", type=Path, help="Разрешенные производные")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.repo.resolve()):
        parser.error("Выходной каталог должен находиться вне копии")
    args.output.mkdir()

    scope = None
    status, reason = "OK", None
    rows, leaders = [], {}
    try:
        panel = feed.panel(args.data)
        scope = panel["scope"]
        rows, leaders = analyze(panel)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        status, reason = "STOP", REASONS.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": scope, "selection": rows,
        "largest_direction": leaders, "order_submission": "STOP",
        "execution": "UNKNOWN", "slippage": "UNKNOWN",
    }
    with (args.output / "selection.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
