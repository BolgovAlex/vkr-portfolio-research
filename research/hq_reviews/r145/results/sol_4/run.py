"""Открытые результаты стресс-проверки годовой границы"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r145 import feed
from r145.results.sol_4.analysis import SCENARIOS, by_schedule, examine, headroom
from r145.results.sol_4.publication import investment_release
from r145.results.sol_4.report import section

RATES = (
    "book", "fee_bp", "slip_bp", "price_percent", "months", "full", "cut", "stop", "exit_only", "new_stop",
    "fixed_tested", "fixed_pass", "fixed_fail", "fixed_cash_fail", "fixed_name_fail", "fixed_stock_fail",
    "paired", "reduced", "fixed10_pass", "investment_months", "mean_cut_pp", "cut_support", "cut_status",
)
CAPS = (
    "book", "months", "stop10", "no_turnover", "zero", "positive", "cash_binds", "name_binds",
    "stock_binds", "pass_1bp", "pass_100bp",
)
REASONS = {
    "Сигнал": "CALENDAR_MISMATCH", "Закрытие": "CLOSE_MISMATCH", "Граница": "HISTORY_SCOPE",
    "Архивная оценка": "ARCHIVE_BALANCE", "Изменение цены": "INVALID_OUTCOME",
} | {
    r: r for r in (
        "CALENDAR_MISMATCH", "HISTORY_SCOPE", "BASE10_INFEASIBLE", "BASELINE_CHECK",
        "PROTECTION_STATUS", "PROTECTION_LIMIT", "COST_MONOTONICITY", "CAP_CHECK",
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
    investments = investment_release(books)
    rates = [
        by_schedule(cases, book, *rate) | investments[book, rate]
        for book, cases in books.items() for rate in SCENARIOS
    ]
    limits = [headroom(cases, book) for book, cases in books.items()]
    return rates, limits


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
    rates, limits = [], []
    try:
        # Передаем в расчеты только поля сигнала
        rows.extend({k: v for k, v in row.items() if k not in ("r", "g")} for row in feed.walk(args.data))
        rates, limits = analyze(rows)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        status, reason = "STOP", REASONS.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": feed.scope(rows), "rates": rates, "headroom": limits,
        "order_submission": "STOP", "execution": "UNKNOWN", "annual_var": "UNKNOWN",
    }
    for name, columns, records in (("rates", RATES, rates), ("headroom", CAPS, limits)):
        write_csv(args.output / (name + ".csv"), columns, records)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
