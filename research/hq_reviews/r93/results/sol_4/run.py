"""Проверка шести архивных сравнений и изолированных примеров"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from examples import isolated_results
from r93_sol4_execution import MODELS, YEARS, Issue, compare_rows
from report import section

BASE_SHA = "e16f714971df067268e9d08d941ba39650f3692f"
HQ = Path("research/hq_reviews")
MANIFEST = HQ / "r93/sol_4.sha256"
BENCHMARK = HQ / "r92/acceptance/output/orders.csv"
SCHEDULE = HQ / "r82/shared/schedule.csv"
PAIRS = (("H", "M"), ("H", "B"), ("B", "M"))
ARCHIVE = "R92_SAVED_SYNTHETIC_ORDERS"
INTEGERS = (
    "order_change", "filled", "signal_mark_cents", "close_cents", "limit_cents",
    "gross_micro", "fee_micro", "signal_nominal_micro", "quote_move_micro_at_order_size",
)


def _read(root, name):
    with (root / name).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def normalize(row):
    result = dict(row)
    for name in INTEGERS:
        result[name] = int(row[name]) if row[name] else None
    if row["required_exit"] not in {"True", "False"}:
        raise ValueError(f"Неизвестный признак обязательного выхода: {row['date']}, {row['security_id']}")
    result["required_exit"] = row["required_exit"] == "True"
    return result


def archive(root):
    calendars = {year: {} for year in YEARS}
    for record in _read(root, SCHEDULE):
        year, signal, date = (record[name] for name in ("year", "signal", "next_session"))
        if year not in calendars or signal in calendars[year]:
            raise ValueError(f"Конфликт сетки R82: {year}, {signal}")
        calendars[year][signal] = date
    if any(len(by_signal) != 12 or len(set(by_signal.values())) != 12 for by_signal in calendars.values()):
        raise ValueError("Неполное расписание 12 исполнений на старт")

    books = defaultdict(list)
    for record in _read(root, BENCHMARK):
        year, model, signal, date = (record[name] for name in ("year", "model", "signal", "date"))
        if model not in MODELS or calendars.get(year, {}).get(signal) != date:
            raise ValueError(f"Архивная строка вне сетки R82: {year}, {model}, {signal}, {date}")
        books[year, model].append(normalize(record))

    results = []
    for year in YEARS:
        dates = tuple(sorted(calendars[year].values()))
        for left, right in PAIRS:
            results.append(compare_rows(books[year, left], books[year, right], year, left, right, dates))
    return results, sum(map(len, books.values()))


def money_decimals(fields):
    return {f"{key.removesuffix('_micro')}_usd": "" if value is None else format(Fraction(value, 1_000_000), ".6f")
            for key, value in fields.items() if key.endswith("_micro")}


def _bps_decimals(fields):
    return {f"{key}_decimal": "" if value is None else format(Fraction(value), ".12f")
            for key, value in fields.items() if key.endswith(("_bp", "_bp_on_book_bases"))}


def tables(results):
    totals, parts, orders, daily = [], [], [], []
    for record in results:
        key = {"year": record["year"], "pair": record["pair"], "scope": ARCHIVE}
        sums = record["totals"]
        totals.append({**key, "through": record["through"], "execution_dates": record["transitions"],
                       **sums, **money_decimals(sums), **_bps_decimals(sums)})
        for name, part in record["by_part"].items():
            parts.append({**key, "part": name, **part, **money_decimals(part), **_bps_decimals(part)})
        orders.extend({**key, **row} for row in record["rows"])
        daily.extend({**key, **row, **money_decimals(row), **_bps_decimals(row)} for row in record["daily"])
    return totals, parts, orders, daily


def maxima(daily):
    groups = defaultdict(list)
    for row in daily:
        groups[row["year"], row["pair"]].append(row)
    for rows in groups.values():
        top_usd = max(abs(r["quote_move_diff_micro"]) for r in rows)
        comparable = [r for r in rows if r["quote_move_diff_bp"] is not None]
        top_bp = max((abs(Fraction(r["quote_move_diff_bp"])) for r in comparable), default=None)
        for row in rows:
            if abs(row["quote_move_diff_micro"]) == top_usd:
                yield {"criterion": "MAX_ABS_USD", **row}
            if row["quote_move_diff_bp"] is not None and abs(Fraction(row["quote_move_diff_bp"])) == top_bp:
                yield {"criterion": "MAX_ABS_BP", **row}


def sign_gap_rows(daily):
    return [r for r in daily if r["quote_move_diff_bp"] is not None
            and r["quote_move_diff_micro"] * Fraction(r["quote_move_diff_bp"]) < 0]


def generate(root):
    results, source_rows = archive(root)
    totals, parts, orders, daily = tables(results)
    extremes = list(maxima(daily))
    global_max = max(abs(r["quote_move_diff_micro"]) for r in daily)
    global_dates = [r for r in daily if abs(r["quote_move_diff_micro"]) == global_max]
    global_keys = {(r["year"], r["pair"], r["date"]) for r in global_dates}
    extreme_rows = [r | money_decimals(r) for r in orders if (r["year"], r["pair"], r["date"]) in global_keys]
    examples = list(isolated_results(root))
    summary = {
        "base_sha": BASE_SHA,
        "manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "archive_scope": ARCHIVE,
        "archive_orders_sha256": hashlib.sha256((root / BENCHMARK).read_bytes()).hexdigest(),
        "archive_order_rows": source_rows,
        "archive_pairs": len(results),
        "largest_absolute_quote_move_diff_micro": global_max,
        "largest_absolute_quote_move_diff_dates": [
            {"year": r["year"], "pair": r["pair"], "date": r["date"],
             "quote_move_diff_micro": r["quote_move_diff_micro"], "quote_move_diff_bp": r["quote_move_diff_bp"]}
            for r in global_dates
        ],
        "daily_opposite_money_and_bp_signs": len(sign_gap_rows(daily)),
        "example_statuses": dict(Counter(r["result"]["status"] for r in examples)),
        "r93_joint_results": "UNKNOWN",
        "real_execution": "UNKNOWN",
        "market_admission": "STOP",
    }
    return {
        "pairs": totals, "parts": parts, "orders": orders, "daily": daily,
        "maxima": extremes, "extreme_rows": extreme_rows, "examples": examples, "summary": summary,
    }


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    data = generate(root)
    text = section(data)
    out.mkdir()
    for name, rows in data.items():
        if name in {"examples", "summary"}:
            (out / f"{name}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                                              encoding="utf-8")
        else:
            with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except Issue as error:
        raise SystemExit(f"{error.status} {error.key}: {error}") from error
    except (ValueError, KeyError, FileNotFoundError) as error:
        raise SystemExit(f"STOP: {error}") from error
