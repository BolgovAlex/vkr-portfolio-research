"""Диагностика ценовых уровней и статическое сравнение у опубликованной границы"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r99_sol4_analysis import annual_point, cross_prices, depth_row, limits, maxima, misleading, validate_book
from r99_sol4_inputs import (
    BASE_SHA, BOOKS, CASES, KEYS, MODELS, ORDER_KEY, SCOPE, YEARS, Issue, Order, check, frontier,
    optional_whole, point_status, read,
)
from r99_sol4_report import section

LIMIT_FIELDS = ("year", "model", "signal", "security_id", "status", "worst_usd", "average_usd", "first_usd")
DEPTH_FIELDS = ("year", "case", "model", "side", "recorded", "missing", "multi", "full", "partial", "blocked", "short_shares")
COUNT_FIELDS = ("recorded", "missing", "multi", "full", "partial", "blocked", "short_shares", "recorded_shares", "covered_shares")


def _bad(issue: Issue) -> dict:
    return {"status": issue.status, "reason": issue.reason}


def _combine(issues: list[Issue]) -> Issue | None:
    return next((e for e in issues if e.status == "STOP"), issues[0] if issues else None)


def _orders(rows, first_issue):
    books, issues, layout, witnesses = defaultdict(list), defaultdict(list), [], []
    if first_issue is not None:
        for key in BOOKS:
            issues[key].append(first_issue)
    for key, raw in sorted(rows.items(), key=lambda item: (BOOKS.index(item[0][:2]), item[0][2], item[0][3])):
        try:
            order = Order.read(raw)
        except Issue as issue:
            issues[key[:2]].append(issue)
            layout.append({**dict(zip(ORDER_KEY, key, strict=True)), "status": "UNKNOWN",
                           "source_status": issue.status, "reason": issue.reason})
            continue
        books[key[:2]].append(order)
        t = order.ladder.thresholds() if order.ladder is not None else None
        row = limits(key[:2], order, t)
        layout.append(row)
        if t is not None and t.average < t.worst:
            witnesses.append(misleading(row, order, t))
    return books, issues, layout, witnesses


def _yearly(books, years, issues, first_issue):
    nav, results = {}, {}
    for key in BOOKS:
        errors = issues[key]
        if first_issue:
            errors.append(first_issue)
        if not errors:
            try:
                if key not in years:
                    raise Issue("UNKNOWN", "MISSING_YEAR_ROW")
                nav[key] = validate_book(key, books[key], years[key])
            except Issue as issue:
                errors.append(issue)
        found = _combine(errors)
        if found is not None:
            results[key] = found
    return nav, results


def _point(row: dict | None) -> tuple[int | None, int | None, Issue | None]:
    if row is None:
        return None, None, Issue("UNKNOWN", "MISSING_POINT")
    try:
        x, y = optional_whole(row, "x"), optional_whole(row, "y")
        check((x is None or x >= 0) and (y is None or y >= 0), "NEGATIVE_DEPTH")
    except Issue as issue:
        return None, None, issue
    return x, y, None


def _points(source, errors, books, nav, book_issues, layout):
    cross = cross_prices(books)
    depth, combined, annual = [], [], []
    all_first = [r["first_usd"] for r in layout if r["status"] == "OK"]
    expected_u = max(10_000, *all_first) if len(nav) == len(BOOKS) and all_first else None
    for year in YEARS:
        frontier_error = errors.get("frontier")
        bands = ()
        if not frontier_error:
            try:
                bands = frontier(source["frontier"], year)
                if expected_u is not None:
                    check(bands[0].u == expected_u, "FRONTIER_U_CONFLICT")
            except Issue as issue:
                frontier_error = issue
                bands = ()
        year_issues = [book_issues[k] for k in book_issues if k[0] == year]
        if year in cross:
            year_issues.append(cross[year])
        if frontier_error is not None:
            year_issues.append(frontier_error)
        for case in CASES:
            x, y, point_error = _point(source["points"].get((year, case)))
            point_error = errors.get("points", point_error)
            try:
                status, reason = point_status(bands, x, y)
            except Issue as issue:
                point_error = issue
                status, reason = issue.status, issue.reason
            if point_error is not None:
                status, reason = point_error.status, point_error.reason
            meta = {"year": year, "case": case, "x": x, "y": y, "frontier_status": status, "frontier_reason": reason}
            rows = [
                depth_row(meta, model, side, d, books[year, model], book_issues.get((year, model)) or point_error)
                for model in MODELS for side, d in (("BUY", x), ("SELL", y))
            ]
            all_reasons = year_issues + ([point_error] if point_error is not None else [])
            comparison = annual_point(meta, rows, nav, _combine(all_reasons))
            tag = "JOINT_ADMITTED" if comparison["status"] == "PASS" else "ORDER_REQUIREMENTS"
            depth.extend({**r, "scope": tag} for r in rows)
            annual.append(comparison)
            counts = {name: sum(r[name] for r in rows) if all(r.get(name) is not None for r in rows) else None
                      for name in COUNT_FIELDS}
            combined.append({**meta, **counts, "scope": tag, "annual_status": comparison["status"],
                             "reason": comparison["reason"]})
    return depth, combined, annual, cross


def calculate(root: Path) -> tuple[dict[str, list[dict]], dict]:
    source, source_errors = {}, {}
    for name in KEYS:
        try:
            source[name] = read(root, name)
        except Issue as issue:
            source[name], source_errors[name] = {}, issue
    books, order_issues, layout, witnesses = _orders(source["orders"], source_errors.get("orders"))
    nav, book_issues = _yearly(books, source["years"], order_issues, source_errors.get("years"))
    depth, points, annual, cross = _points(source, source_errors, books, nav, book_issues, layout)
    witness = max(witnesses, key=lambda r: (r["depth_gap_usd"], r["year"], r["model"], r["execution"], r["security_id"]),
                  default=None)
    max_breach = max((Fraction(r["limit_breach_bp"]) for r in witnesses), default=None)
    thresholds = maxima(layout, witnesses, YEARS)
    resolved = (not (source_errors or book_issues or cross) and all(r["status"] in {"PASS", "FAIL"} for r in annual)
                and all(r["status"] in {"PASS", "FAIL"} for r in depth))
    manifest = root / SCOPE / "sol_4.sha256"
    stats = {
        "role": "sol_4", "status": "OK" if resolved else "PARTIAL" if layout else "STOP",
        "base_sha": BASE_SHA, "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else "UNKNOWN",
        "submissions": len(layout), "level_statuses": dict(Counter(r["status"] for r in layout)),
        "average_false_pass": len(witnesses), "largest_depth_gap": witness,
        "max_limit_breach_bp": str(max_breach) if max_breach is not None else "UNKNOWN",
        "depth_rows": len(depth), "point_statuses": dict(Counter(r["status"] for r in annual)),
        "thresholds_by_year_side": thresholds, "book_issues": {"/".join(key): _bad(v) for key, v in book_issues.items()},
        "source_issues": {key: _bad(v) for key, v in source_errors.items()}, "cross_price_issues": {y: _bad(v) for y, v in cross.items()},
        "scope": "FIXED_ARCHIVE_CONDITIONAL_LADDER_US", "actual_depth": "UNKNOWN",
        "actual_execution": "UNKNOWN", "market_admission": "STOP",
    }
    return {
        "levels": layout, "average_errors": witnesses, "threshold_summary": thresholds, "depth": depth,
        "points_summary": points, "annual_points": annual,
    }, stats


def run(root: Path, out: Path) -> None:
    tables, stats = calculate(root)
    out.mkdir()
    required = {"levels": LIMIT_FIELDS, "depth": DEPTH_FIELDS, "average_errors": ("year", "model", "signal", "security_id")}
    for name, rows in tables.items():
        fields = list(dict.fromkeys([*required.get(name, ()), *(k for r in rows for k in r)]))
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(stats, tables), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
