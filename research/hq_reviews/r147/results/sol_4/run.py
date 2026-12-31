"""Сводки двух способов защиты при едином смещении цены"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r147 import feed
from r147.results.sol_4.analysis import aggregate, examine
from r147.results.sol_4.publication import release
from r147.results.sol_4.report import section

SIGNAL = ("book", "day", "end", "ready", "x", "c", "e", "due", "remaining", "a", "clip", "ray", "status")
COUNTS = (
    "book", "months", "ready", "old_stop", "new_stop", "full", "cut", "stop", "cap_shrunk",
    "paired", "active_paired", "positive", "material", "base_material", "persisted", "lost", "gained",
    "gap_grows", "gap_shrinks", "higher_cost", "lower_cost", "higher_D2", "lower_D2",
    "clip_reversed", "ray_reversed", "ray_buy_clip_sell", "ray_sell_clip_buy",
    "clip_fixed_pass", "clip_fixed_fail", "clip_fixed_multiple", "ray_fixed_pass", "ray_fixed_fail", "ray_fixed_multiple",
)
PATTERNS = ("book", "arm", "pattern", "months")
MEANS = ("book", "metric", "active_months", "mean_pp", "support", "status")
REASONS = {
    "Сигнал": "CALENDAR_MISMATCH", "Закрытие": "CLOSE_MISMATCH", "Граница": "HISTORY_SCOPE",
    "Изменения": "INVALID_OUTCOME", "Сроки": "OBLIGATION_MISMATCH",
    "Нет доказательства при таком числе бумаг": "CERTIFICATE",
    "Касание защиты": "INVALID_TOUCH", "Пропорциональное сокращение": "RAY_CHECK",
    "Сопоставление вложений": "INVESTMENT_ORDER", "Несогласованный отказ": "PLAN_STATUS",
} | {
    r: r for r in (
        "CALENDAR_MISMATCH", "HISTORY_SCOPE", "PLAN_STATUS", "PROTECTED_PLAN", "DECOMPOSITION",
        "FIXED_LOSS", "COMMON_CAP", "PRICE_MONOTONICITY", "EXTRA_NEGATIVE",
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

    counts, patterns = [], []
    for book, cases in books.items():
        line, overlaps = aggregate(cases, book)
        counts.append(line)
        patterns.extend(overlaps)
    return counts, patterns, release(books)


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
    counts, patterns, means = [], [], []
    try:
        rows.extend({k: row[k] for k in SIGNAL} for row in feed.walk(args.data))
        counts, patterns, means = analyze(rows)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        status, reason = "STOP", REASONS.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": feed.scope(rows), "counts": counts,
        "patterns": patterns, "means": means,
        "order_submission": "STOP", "execution": "UNKNOWN", "annual_var": "UNKNOWN",
    }
    for name, columns, records in (("counts", COUNTS, counts), ("patterns", PATTERNS, patterns), ("means", MEANS, means)):
        write_csv(args.output / (name + ".csv"), columns, records)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
