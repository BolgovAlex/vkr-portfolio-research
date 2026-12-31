"""Открытая проверка сдвига цены сейчас и при следующем выходе"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r146 import feed
from r146.results.sol_4.analysis import aggregate, examine
from r146.results.sol_4.api import GRID
from r146.results.sol_4.publication import release
from r146.results.sol_4.report import section

SIGNAL = ("book", "day", "end", "ready", "x", "c", "e", "due", "remaining", "cap", "guard", "wipe", "status")
RATES = (
    "book", "slip_bp", "price_percent", "months", "full", "cut", "stop", "original_stop",
    "fixed_pass", "fixed_fail", "fail_D1", "fail_D2", "fail_name", "fail_stock",
    "multiple_fail", "paired", "reduced", "new_stop", "wipe_stop", "paired_wipe", "above_wipe", "guard_only",
    "common_months", "cut_mean_pp", "cut_support", "cut_status", "vs_wipe_mean_pp", "vs_wipe_support", "vs_wipe_status",
)
PATTERNS = ("book", "slip_bp", "price_percent", "pattern", "months")
SPLIT = ("book", "slip_bp", "price_percent", "stage", "common_months", "mean_pp", "support", "status")
REASONS = {
    "Сигнал": "CALENDAR_MISMATCH", "Закрытие": "CLOSE_MISMATCH", "Граница": "HISTORY_SCOPE",
    "Изменения": "INVALID_OUTCOME", "Покрытие обязательств": "OBLIGATION_MISMATCH",
    "Граница защиты": "GUARD_CHECK", "Базовая ликвидация": "LIQUIDATION",
} | {
    r: r for r in (
        "CALENDAR_MISMATCH", "HISTORY_SCOPE", "PLAN_STATUS", "GUARD_CHECK", "COST_MONOTONICITY",
        "WIPE_ORDER", "BASELINE_CHECK", "SLACK_SPLIT",
    )
}


def analyze(rows):
    if len(rows) != len(feed.BOOKS) * (len(feed.DAYS) - 1):
        raise ValueError("HISTORY_SCOPE")
    dates = zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True)
    expected = ((book, day, end) for day, end in dates for book in feed.BOOKS)
    books = {book: [] for book in feed.BOOKS}
    for row, key in zip(rows, expected, strict=True):
        if (row["book"], row["day"], row["end"]) != key:
            raise ValueError("CALENDAR_MISMATCH")
        books[row["book"]].append(examine(row))
    stocks, split = release(books)
    rates, patterns = [], []
    for book, cases in books.items():
        for bp in GRID:
            line, overlaps = aggregate(cases, book, bp)
            rates.append(line | stocks[book, bp])
            patterns.extend(overlaps)
    return rates, patterns, split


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
    rates, patterns, split = [], [], []
    try:
        rows.extend({k: row[k] for k in SIGNAL} for row in feed.walk(args.data))
        rates, patterns, split = analyze(rows)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        status, reason = "STOP", REASONS.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": feed.scope(rows), "rates": rates,
        "patterns": patterns, "fixed_loss_split": split,
        "order_submission": "STOP", "execution": "UNKNOWN", "annual_var": "UNKNOWN",
    }
    for name, columns, records in (
        ("rates", RATES, rates), ("patterns", PATTERNS, patterns), ("fixed_loss", SPLIT, split),
    ):
        write_csv(args.output / (name + ".csv"), columns, records)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
