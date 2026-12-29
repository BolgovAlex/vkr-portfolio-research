"""Повтор расчета R88 Sol 4 из опубликованных проекций"""

import csv
import hashlib
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from cta import parse_header, r87_accepts
from examples import parser_checks
from report import section
from sale import FEE, SHARES, Sale

BASE_SHA = "87e457c4bdab16c382b648de9e16c4ba718dc0ac"
BASE = Path("research/hq_reviews")
HEADERS = BASE / "r88/shared/headers.csv"
REFERENCE = BASE / "r88/shared/reference.csv"
PRIORITY = BASE / "r86/acceptance/output/priority.csv"
JOINT = BASE / "r87/acceptance/output/joint.csv"
RECEIPTS = BASE / "r87/shared/receipts.csv"
MANIFEST = BASE / "r88/sol_4.sha256"
KEY = ("year", "signal", "date", "security_id")
SCENARIOS = ("BP_000", "BP_001", "BP_010", "BP_100", "CENT_1")
SIGNS = ("POSITIVE", "ZERO", "NEGATIVE", "UNKNOWN")


def read_csv(root, path):
    with (root / path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def indexed(rows):
    by_key = {}
    for row in rows:
        key = tuple(row[name] for name in KEY)
        if key in by_key:
            raise ValueError(f"Повтор ключа {key}")
        by_key[key] = row
    return by_key


def display(value):
    return "" if value is None else format(value, ".12f")


def sign(value):
    if value is None:
        return "UNKNOWN"
    if value > 0:
        return "POSITIVE"
    return "ZERO" if value == 0 else "NEGATIVE"


def old_change(sale, old_rate):
    if sale.rate_usd is None or not old_rate:
        return None
    return Sale(sale.previous_cents, sale.price_cents, Fraction(old_rate)).change()


def cent_change(sale, cent):
    return None if cent is None else sale.change(Fraction(cent) / sale.price_cents)


def sales_tables(root):
    reference = indexed(read_csv(root, REFERENCE))
    prior_r86 = indexed(read_csv(root, PRIORITY))
    comparison_r87 = indexed(read_csv(root, JOINT))
    if reference.keys() != prior_r86.keys() or reference.keys() != comparison_r87.keys():
        raise ValueError("Разные множества ключей R86, R87 и R88")
    thresholds, grid = [], []
    for key in sorted(reference):
        ref, prior, comparison = reference[key], prior_r86[key], comparison_r87[key]
        if (
            prior["candidate_cents"] != comparison["candidate_cents"]
            or ref["cta_cents"] != comparison["cta_cents"]
            or ref["symbol"] != comparison["symbol"]
            or ref["price_status_r86"] != prior["price_status"]
        ):
            raise ValueError(f"Расхождение таблиц на ключе {key}")
        previous, price = Fraction(prior["prev_cents"]), Fraction(prior["candidate_cents"])
        rate = Fraction(ref["model_rate_usd"]) if ref["model_rate_usd"] else None
        sale = Sale(previous, price, rate)
        border = sale.threshold()
        root_shift = border.fraction
        initial = sale.change()
        last_change = cent_change(sale, border.last_cent)
        first_bad_change = cent_change(sale, border.first_bad_cent)
        base = dict(zip(KEY, key, strict=True))
        cta = ref["cta_cents"]
        reason = ref["basis"] if rate is None else ""
        thresholds.append({
            **base,
            "model_rate_usd": ref["model_rate_usd"],
            "change_after_fee_usd": display(initial),
            "threshold_bp": display(root_shift * 10_000 if root_shift is not None else None),
            "last_cent": border.last_cent,
            "first_bad_cent": border.first_bad_cent,
            "status": border.status,
            "reason": reason,
            "symbol": ref["symbol"],
            "rate_basis": ref["basis"],
            "rate_identity": ref["identity"],
            "previous_cents": prior["prev_cents"],
            "candidate_cents": prior["candidate_cents"],
            "price_status_r86": ref["price_status_r86"],
            "cta_cents": cta,
            "cta_matches_candidate": int(Fraction(cta) == price) if cta else "",
            "right_usd": display(SHARES * rate if rate is not None else None),
            "change_without_sale_usd": display(price - previous + SHARES * rate if rate is not None else None),
            "sign_at_zero": sign(initial),
            "threshold_pct": display(root_shift * 100 if root_shift is not None else None),
            "threshold_bp_exact": str(root_shift * 10_000) if root_shift is not None else "",
            "one_cent_bp": display(10_000 / price),
            "change_at_last_cent_usd": display(last_change),
            "sign_at_last_cent": sign(last_change) if border.last_cent is not None else "",
            "change_at_first_bad_cent_usd": display(first_bad_change),
            "sign_at_first_bad_cent": sign(first_bad_change) if border.first_bad_cent is not None else "",
            "r87_secondary_rate_usd": comparison["secondary_usd"],
            "r87_secondary_change_after_fee_usd": display(old_change(sale, comparison["secondary_usd"])),
            "r87_scaled_rate_usd": comparison["scaled_usd"],
            "r87_scaled_change_after_fee_usd": display(old_change(sale, comparison["scaled_usd"])),
        })
        shifts = (Fraction(0), Fraction(1, 10_000), Fraction(1, 1000), Fraction(1, 100), 1 / price)
        for scenario, shift in zip(SCENARIOS, shifts, strict=True):
            change = sale.change(shift)
            grid.append({
                **base,
                "scenario": scenario,
                "shift_bp": display(shift * 10_000),
                "shift_cent": display(shift * price),
                "change_after_fee_usd": display(change),
                "sign": sign(change),
                "reason": reason,
                "cta_pair": int(bool(cta)),
            })
    return thresholds, grid


def headers_table(root):
    rows = []
    for row in sorted(read_csv(root, HEADERS), key=lambda item: item["date"]):
        day, banner, fields = (row[key] for key in ("date", "banner", "fields"))
        header = parse_header(day, banner, fields)
        rows.append({
            "date": day,
            "schema": header.schema,
            "r87_accept": int(r87_accepts(day, banner, fields)),
            "status": header.status,
            "layout": header.layout,
            "columns": len(header.columns) if header.columns else "",
            "reason": header.reason,
            "trade_rows_status": "UNKNOWN",
            "source": HEADERS.as_posix(),
            "object_id": row["oid"],
            "prefix_sha256": row["prefix_sha256"],
        })
    return rows


def refusals_table(receipts):
    return [{
        "date": row["date"],
        "r87_status": row["status"],
        "status": "STOP",
        "cause_status": "UNKNOWN",
        "reason": "AGGREGATE_RECEIPT_WITHOUT_ORIGINAL_HEADER",
        "expected_bytes": row["expected_bytes"],
        "observed_bytes": row["observed_bytes"],
        "retained": row["retained"],
        "source": RECEIPTS.as_posix(),
    } for row in sorted(receipts, key=lambda x: x["date"]) if row["status"] != "PASS"]


def group_report(rows, grid):
    dates = {tuple(row[name] for name in KEY) for row in rows}
    local_grid = [row for row in grid if tuple(row[name] for name in KEY) in dates]
    counts = {}
    for scenario in SCENARIOS:
        signs = Counter(row["sign"] for row in local_grid if row["scenario"] == scenario)
        counts[scenario] = {label: signs[label] for label in SIGNS}
    bounds = [Fraction(row["threshold_bp_exact"]) for row in rows if row["threshold_bp_exact"]]
    return {
        "cases": len(rows),
        "status_counts": dict(Counter(row["status"] for row in rows)),
        "threshold_bp_min": display(min(bounds, default=None)),
        "threshold_bp_max": display(max(bounds, default=None)),
        "signs": counts,
    }


def summarize(root, thresholds, grid, headers, receipts, stopped, checks):
    confirmed = [row for row in thresholds if row["cta_cents"]]
    cent_bp = [10_000 / Fraction(row["candidate_cents"]) for row in thresholds]
    return {
        "base_sha": BASE_SHA,
        "inputs_manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "country": "US",
        "years": sorted({row["year"] for row in thresholds}),
        "shares": SHARES,
        "sales_only_fee_bp": int(FEE * 10_000),
        "economics": {
            "all": group_report(thresholds, grid),
            "cta_pair": group_report(confirmed, grid),
            "without_cta_pair": group_report([row for row in thresholds if not row["cta_cents"]], grid),
            "by_year": {
                year: group_report([row for row in thresholds if row["year"] == year], grid)
                for year in sorted({row["year"] for row in thresholds})
            },
            "cta_exact_price_matches": sum(row["cta_matches_candidate"] for row in confirmed),
            "one_cent_bp_min": display(min(cent_bp)),
            "one_cent_bp_max": display(max(cent_bp)),
        },
        "technical": {
            "examples": len(headers),
            "r87_rule_ok": sum(row["r87_accept"] for row in headers),
            "parser_ok": sum(row["status"] == "OK" for row in headers),
            "layouts": dict(Counter(row["layout"] for row in headers)),
            "r87_receipt_status_counts": dict(Counter(row["status"] for row in receipts)),
            "date_overlap_with_r87": len({row["date"] for row in headers} & {row["date"] for row in receipts}),
            "prior_stop": len(stopped),
            "prior_stop_matching_sizes": sum(row["expected_bytes"] == row["observed_bytes"] for row in stopped),
            "prior_stop_cause_unknown": sum(row["cause_status"] == "UNKNOWN" for row in stopped),
            "synthetic_checks_passed": len(checks),
        },
        "real_execution": "UNKNOWN",
        "cash_availability": "UNKNOWN",
        "trading_admission": "STOP",
    }


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Путь для результата должен быть абсолютным")
    thresholds, grid = sales_tables(root)
    headers = headers_table(root)
    receipts = read_csv(root, RECEIPTS)
    stopped = refusals_table(receipts)
    checks = parser_checks()
    summary = summarize(root, thresholds, grid, headers, receipts, stopped, checks)
    out.mkdir()
    write_csv(out, "thresholds.csv", thresholds)
    write_csv(out, "grid.csv", grid)
    write_csv(out, "headers.csv", headers)
    write_csv(out, "r87_refusals.csv", stopped)
    write_csv(out, "parser_checks.csv", checks)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary, thresholds, grid), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
