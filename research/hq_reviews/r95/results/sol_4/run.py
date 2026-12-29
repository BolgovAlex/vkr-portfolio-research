"""Дневная поправка, месячные разности и границы расчетной кассы"""

import csv
import hashlib
import json
import sys
from collections import Counter
from fractions import Fraction
from math import prod
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from account import BP, DRAWDOWN_CAP, RATES, Issue, combined, exact, known_sum, log_monthly_bp, practical_band
from calculator import fields, funding, packet_steps, value_at_rates
from data import DAYS, MANIFEST, MODELS, MONTHS, NUMBERS, PACKETS, PAIRS, SOURCE_SHA, YEARS, BookInput, load
from report import section


def logged(relative: Fraction, months: int = 12) -> str:
    return format(log_monthly_bp(relative, months), ".12f")


def order_sign(relative: Fraction) -> str:
    return "+" if relative > 1 else "-" if relative < 1 else "0"


def archive_missing(book: BookInput):
    return known_sum(book.months[i].orders.missing if i in book.months else None for i in NUMBERS)


def _annual_book(book, path, rate, daily):
    start, end = (next(iter(path.values)), next(reversed(path.values))) if path.values else ("", "")
    base_end, adjusted_end = book.days.get(end), path.values.get(end)
    patch = adjusted_end - base_end if adjusted_end is not None and base_end is not None else None
    growth = path.growth
    return {
        "year": book.year, "model": book.model, "rate_bp": rate, **fields(path.issue), "start": start, "end": end,
        "valued_closes": len(path.values), "archive_closes": len(daily),
        "first_nonpositive": path.first_nonpositive, "minimum_adjusted_nav_usd_exact": exact(path.minimum),
        "end_adjusted_nav_usd_exact": exact(adjusted_end), "end_adjustment_usd_exact": exact(patch),
        "growth_q": exact(growth), "return_q": exact(growth - 1 if growth is not None else None),
        "max_drawdown_q": exact(path.risk.value if path.risk else None),
        "drawdown_peak": path.risk.peak if path.risk else "", "drawdown_trough": path.risk.trough if path.risk else "",
        "missing": exact(archive_missing(book)),
    }


def _pair(base, left, right, path_left, path_right, bp):
    issue = combined(path_left.issue, path_right.issue)
    growth_left, growth_right = path_left.growth, path_right.growth
    risk_left, risk_right = path_left.risk, path_right.risk
    end_gap = None
    if growth_left is not None and growth_right is not None:
        end_gap = path_left.values[next(reversed(path_left.values))] - path_right.values[next(reversed(path_right.values))]
    dd_gap = risk_left.value - risk_right.value if risk_left and risk_right else None
    monthly, relative, monthly_issues = [], None, []
    for number in NUMBERS:
        month_left, month_right = left.months.get(number), right.months.get(number)
        reference = month_left or month_right
        start, end = (reference.ends.start, reference.ends.end) if reference else ("", "")
        pair_issue = issue
        if month_left is None or month_right is None:
            pair_issue = combined(pair_issue, Issue("UNKNOWN", "MONTH_BOUNDARY_MISSING"))
        elif month_left.ends != month_right.ends:
            pair_issue = combined(pair_issue, Issue("STOP", "MONTH_BOUNDARY_CONFLICT"))
        ratio = None
        if pair_issue is not None:
            monthly_issues.append(pair_issue)
        else:
            ratio = (path_left.values[end] / path_left.values[start]) / (path_right.values[end] / path_right.values[start])
        monthly.append({
            **base, "rate_bp": bp, "month": number, "start": start, "end": end, **fields(pair_issue),
            "relative_growth_q": exact(ratio), "log_diff_bp": logged(ratio, 1) if ratio is not None else "",
            "sign": order_sign(ratio) if ratio is not None else "",
        })
    issue = combined(issue, *monthly_issues)
    if issue is None and growth_left is not None and growth_right is not None:
        relative = prod((Fraction(row["relative_growth_q"]) for row in monthly), start=Fraction(1))
        if relative != growth_left / growth_right:
            issue = Issue("STOP", "MONTH_TELESCOPE_CONFLICT")
            relative = None
    annual = {
        **base, "rate_bp": bp, **fields(issue),
        "mean_bp": logged(relative) if relative is not None else "", "annual_relative_q": exact(relative),
        "sign": order_sign(relative) if relative is not None else "",
        "practical_band": practical_band(relative) if relative is not None else "",
        "mean_from_closed_months": sum(bool(r["relative_growth_q"]) for r in monthly),
        "annual_end_gap_usd_exact": exact(end_gap),
        "dd_diff_q": exact(dd_gap),
        "dd_gap_within_5pp": int(dd_gap <= DRAWDOWN_CAP) if dd_gap is not None else "",
        "missing_left": exact(archive_missing(left)), "missing_right": exact(archive_missing(right)),
    }
    return annual, monthly


def pair_tables(books, paths):
    panel, annual_pairs, monthly_pairs = [], [], []
    for year in YEARS:
        for lmodel, rmodel in PAIRS:
            base = {"year": year, "pair": f"{lmodel}-{rmodel}"}
            left, right = books[year, lmodel], books[year, rmodel]
            rows = {}
            for bp in RATES:
                annual, monthly = _pair(base, left, right, paths[year, lmodel][bp], paths[year, rmodel][bp], bp)
                rows[bp] = annual
                monthly_pairs.extend(monthly)
            base_row, ten = rows[3], rows[10]
            previous = None
            for row in rows.values():
                band = row["practical_band"]
                row["practical_changed_from_3"] = int(band != base_row["practical_band"]) if band and base_row["practical_band"] else ""
                row["practical_changed_from_previous_rate"] = int(band != previous) if band and previous else ""
                annual_pairs.append(row)
                previous = band
            issue = combined(*(Issue(row["status"], row["reason"]) for row in (base_row, ten) if row["status"] != "OK"))
            if not base_row["missing_left"] or not base_row["missing_right"]:
                issue = combined(issue, Issue("UNKNOWN", "ANNUAL_MISSING_COUNT_UNAVAILABLE"))
            panel.append({
                **base, **fields(issue), "mean_bp": base_row["mean_bp"], "dd_diff_q": base_row["dd_diff_q"],
                "mean_10_bp": ten["mean_bp"], "dd_10_diff_q": ten["dd_diff_q"],
                "missing_left": base_row["missing_left"], "missing_right": base_row["missing_right"],
                "practical_at_3": base_row["practical_band"], "practical_at_10": ten["practical_band"],
            })
    return panel, annual_pairs, monthly_pairs


def generate(books):
    daily, annual_book_rows, packet_rows, funding_rows, limits = [], [], [], [], []
    paths = {}
    for key, book in books.items():
        steps = packet_steps(book)
        values, paths[key] = value_at_rates(book, steps)
        daily.extend({"year": book.year, "model": book.model, **item} for item in values)
        annual_book_rows.extend(_annual_book(book, paths[key][bp], bp, values) for bp in RATES)
        packets, cash, bound = funding(book, steps)
        packet_rows.extend(packets)
        funding_rows.extend(cash)
        limits.append(bound)
    panel, annual_pairs, monthly_pairs = pair_tables(books, paths)
    return {
        "panel": panel, "annual_pairs": annual_pairs, "monthly_pairs": monthly_pairs, "annual_books": annual_book_rows,
        "daily": daily, "packets": packet_rows, "funding": funding_rows, "cash_limits": limits,
    }


def _witness(tables):
    for annual in tables["annual_pairs"]:
        if (annual["pair"], annual["rate_bp"], annual["sign"]) != ("B-M", 10, "+"):
            continue
        year, rate = annual["year"], annual["rate_bp"]
        candidates = [r for r in tables["packets"] if (r["year"], r["rate_bp"], r["cash_check"]) == (year, rate, "DEFICIT")
                      and r["model"] in ("B", "M")]
        if not candidates:
            continue
        example = min(candidates, key=lambda r: (r["signal"], r["model"]))
        other_book = next(r for r in tables["funding"] if (r["year"], r["model"], r["rate_bp"]) == (year, "M", 10))
        bound = {r["model"]: r["rate_max_q"] for r in tables["cash_limits"]
                 if r["year"] == year and r["model"] in ("B", "M")}
        return {"annual": annual, "packet": example, "M_funding": other_book["arithmetic_result"], "cash_limits": bound}
    return None


def summarize(root, tables):
    cross_year = []
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        for rate in RATES:
            rows = [r for r in tables["annual_pairs"] if r["rate_bp"] == rate and r["pair"] == pair]
            ratios = [Fraction(r["annual_relative_q"]) for r in rows if r["annual_relative_q"]]
            cross_year.append({
                "pair": pair, "rate_bp": rate, "years_available": len(ratios),
                "equal_year_mean_monthly_bp": logged(prod(ratios, start=Fraction(1)), 36) if len(ratios) == len(YEARS) else "",
                "min_monthly_bp": logged(min(ratios)) if len(ratios) == len(YEARS) else "",
                "max_monthly_bp": logged(max(ratios)) if len(ratios) == len(YEARS) else "",
            })
    return {
        "base_sha": SOURCE_SHA, "scope": "STATIC_FIXED_RECORDED_NOTIONAL_US_DEVELOPMENT",
        "sha256": {file.name: hashlib.sha256((root / file).read_bytes()).hexdigest()
                   for file in (DAYS, MONTHS, PACKETS, MANIFEST)},
        "rates_bp": RATES, "practical_monthly_bp": logged(Fraction(1005, 1000)), "panel_rows": len(tables["panel"]),
        "panel_statuses": dict(Counter(r["status"] for r in tables["panel"])),
        "daily_archive_3bp_equal": sum(bool(r.get("nav_at_3bp_usd_exact"))
                                      and r["nav_at_3bp_usd_exact"] == r["archived_nav_usd_exact"] for r in tables["daily"]),
        "count_positive_closes_by_rate_bp": {rate: sum(r.get(f"positive_at_{rate}bp", 0) for r in tables["daily"])
                                             for rate in RATES},
        "deficit_books_by_rate_bp": {rate: sum(r["rate_bp"] == rate and r["arithmetic_result"] == "DEFICIT"
                                               for r in tables["funding"]) for rate in RATES},
        "missing_by_year": {year: exact(known_sum(Fraction(r["missing"]) if r["missing"] else None
                                                  for r in tables["annual_books"] if (r["year"], r["rate_bp"]) == (year, 3)))
                            for year in YEARS},
        "comparison_by_rate": cross_year,
        "positive_BM_with_deficit_at_10bp": _witness(tables),
        "spendability": "UNKNOWN", "actual_execution": "UNKNOWN", "market_admission": "STOP",
    }


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    tables = generate(load(root))
    stats = summarize(root, tables)
    text = section(stats, tables)
    out.mkdir()
    for name, rows in tables.items():
        names = list(dict.fromkeys(key for row in rows for key in row))
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=names, lineterminator="\n")
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, FileNotFoundError) as error:
        raise SystemExit(f"STOP: {error}") from error
