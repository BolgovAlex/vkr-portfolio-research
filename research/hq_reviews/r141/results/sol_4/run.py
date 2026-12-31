"""Сводки повторного использования месяцев по фиксированным счетам R141"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r141 import feed
from r141.results.sol_4.api import clusters, exceedance_starts, interval_counts, month_counts
from r141.results.sol_4.report import section

INPUT_REASONS = {
    "Нарушена пара сигнал и закрытие": "CALENDAR_MISMATCH",
    "Подстановка по положительной позиции": "MISSING_HELD_OUTCOME",
    "Неверная граница истории": "HISTORY_SCOPE",
    "Нет полных положительных множителей за год": "INVALID_MONTHLY_MULTIPLIER",
    "Не определена стоимость через год": "INVALID_YEARLY_MULTIPLIER",
}

BOOK_COLUMNS = ("book", "above", "groups", "disjoint", "union_months", "peak", "longest")
PAIR_COLUMNS = (
    "candidate", "control", "both_windows", "candidate_only_windows", "control_only_windows",
    "union_windows", "shared_months", "union_months", "union_groups",
)


def pair_counts(x, y, x_months, y_months):
    union = x | y
    groups, _, _ = interval_counts(sorted(union))
    return {
        "both_windows": len(x & y),
        "candidate_only_windows": len(x - y), "control_only_windows": len(y - x),
        "union_windows": len(union), "shared_months": len(x_months & y_months),
        "union_months": len(x_months | y_months), "union_groups": groups,
    }


def check_main(starts, counts, months):
    """Независимая проверка по префиксам месяцев"""
    best = [0] * (months + 1)
    events = [0] * (months + 1)
    for start in starts:
        events[start] += 1
        events[start + feed.YEAR] -= 1
    covered = peak = active = 0
    for end in range(1, months + 1):
        active += events[end - 1]
        covered += int(active > 0)
        peak = max(peak, active)
        best[end] = best[end - 1]
        if end - feed.YEAR in starts:
            best[end] = max(best[end], 1 + best[end - feed.YEAR])
    if (best[-1], covered, peak) != (counts["disjoint"], counts["union_months"], counts["peak"]):
        raise ValueError("CLUSTER_CHECK")


def analyze(panel):
    scope = panel["scope"]
    losses = {b: panel["books"][b]["loss"] for b in feed.BOOKS}
    if any(len(x) != scope["windows"] for x in losses.values()):
        raise ValueError("WINDOW_COUNT")
    books = {b: clusters(loss) for b, loss in losses.items()}
    starts = {b: set(exceedance_starts(loss)) for b, loss in losses.items()}
    months = {b: set(month_counts(indices)) for b, indices in starts.items()}
    for b in ("H", "M"):
        check_main(starts[b], books[b], scope["months"])
    book_rows = [{"book": b, **counts} for b, counts in books.items()]
    pair_rows = [
        {"candidate": x, "control": y, **pair_counts(starts[x], starts[y], months[x], months[y])}
        for x, y in feed.PAIRS
    ]
    return book_rows, pair_rows


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="Корень копии")
    parser.add_argument("output", type=Path, help="Новый каталог вне копии")
    parser.add_argument("data", type=Path, help="Каталог разрешенных производных")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.repo.resolve()):
        parser.error("Выходной каталог должен находиться вне копии")
    args.output.mkdir()

    scope = None
    status, reason = "OK", None
    books, pairs = [], []
    try:
        panel = feed.panel(args.data)
        scope = panel["scope"]
        books, pairs = analyze(panel)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        public = INPUT_REASONS | {s: s for s in ("CLUSTER_CHECK", "WINDOW_COUNT", "NONFINITE_LOSS")}
        status, reason = "STOP", public.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": scope, "books": books, "pairs": pairs,
        "order_submission": "STOP", "market_execution": "UNKNOWN", "future_risk": "UNKNOWN",
    }
    write_csv(args.output / "clusters.csv", BOOK_COLUMNS, books)
    write_csv(args.output / "pairs.csv", PAIR_COLUMNS, pairs)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
