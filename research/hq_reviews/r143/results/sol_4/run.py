"""Статическая чувствительность фиксированных проб R143"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r143 import feed
from r143.results.sol_4.analysis import PRICE_BPS, Probe, break_even, gains, scenario, verify
from r143.results.sol_4.api import CONTROLS
from r143.results.sol_4.publication import log_publication, nominal_publication, root_publication
from r143.results.sol_4.report import section

SCENARIOS = (
    "control", "price_bps", "price_percent", "wins", "ties", "losses", "wins_lost",
    "limit_10", "limit_80", "limit_any", "mean_sign", "meets_practical_threshold",
    "mean_log_bps", "support_months", "status",
)
NOMINALS = ("control", "side", "mean_notional_bps_capital", "support_months", "status")
ROOTS = (
    "control", "status", "price_bps", "price_percent", "support_months", "cost_support_months",
    "limit_10", "limit_80", "limit_any",
)
REASONS = {
    "Календарь": "CALENDAR_MISMATCH", "Закрытие": "CLOSE_MISMATCH", "Пропуск исхода": "MISSING_OUTCOME",
    "Множитель": "INVALID_FACTOR", "Исходный счет B": "BASE_MISMATCH", "Граница истории": "HISTORY_SCOPE",
    "Суммы сделок": "TURNOVER_MISMATCH", "STRESSED_FACTOR": "STRESSED_FACTOR",
    "STRESSED_CAPITAL": "STRESSED_CAPITAL", "BASE_LIMIT": "BASE_LIMIT",
    "MOVED_CHECK": "MOVED_CHECK", "BREAK_EVEN_CHECK": "BREAK_EVEN_CHECK",
    "HISTORY_SCOPE": "HISTORY_SCOPE",
}


def scope_counts(rows):
    moved = tuple(row["groups"]["buy"]["moved"] + row["groups"]["sell"]["moved"] for row in rows)
    return {
        "months": len(rows), "ready": sum(row["ready"] for row in rows),
        "matched": sum(v > 0 for v in moved), "material": sum(v > feed.EPS for v in moved),
    }


def analyze(rows):
    if len(rows) != feed.N:
        raise ValueError("HISTORY_SCOPE")
    cases = {c: tuple(Probe.from_row(row, c) for row in rows) for c in CONTROLS}
    curves = {c: {r: gains(probes, r / 10_000) for r in PRICE_BPS} for c, probes in cases.items()}
    thresholds = {c: break_even(cases[c], v[0], v[PRICE_BPS[-1]]) for c, v in curves.items()}
    for control, probes in cases.items():
        verify(probes, rows, control, curves[control], thresholds[control][1])
    logs = log_publication(curves)
    scenarios = [
        scenario(probes, c, r, curves[c][r], curves[c][0]) | logs[c, r]
        for c, probes in cases.items() for r in PRICE_BPS
    ]
    roots = [
        root_publication(c, *thresholds[c], probes, curves[c], cases[other])
        for (c, probes), other in zip(cases.items(), reversed(CONTROLS), strict=True)
    ]
    return scenarios, nominal_publication(rows, cases), roots


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="Корень копии")
    parser.add_argument("output", type=Path, help="Новый каталог вне копии")
    parser.add_argument("data", type=Path, help="Разрешенные производные")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.repo.resolve()):
        parser.error("Выходной каталог должен находиться вне копии")
    args.output.mkdir()

    rows = []
    status, reason = "OK", None
    scenarios, nominals, roots = [], [], []
    try:
        rows.extend(feed.walk(args.data))
        scenarios, nominals, roots = analyze(rows)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        status, reason = "STOP", REASONS.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": scope_counts(rows),
        "scenarios": scenarios, "nominals": nominals, "break_even": roots,
        "order_submission": "STOP", "execution": "UNKNOWN", "book_depth": "UNKNOWN",
    }
    for name, columns, records in (
        ("scenarios", SCENARIOS, scenarios), ("nominals", NOMINALS, nominals),
        ("break_even", ROOTS, roots),
    ):
        write_csv(args.output / (name + ".csv"), columns, records)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
