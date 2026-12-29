"""Повтор разложения стоимости на закрепленных конечных и месячных оценках"""

import csv
import hashlib
import io
import json
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r100_money import (
    BPS, CHECKS, F, FEES, InputIssue, MAIN_B, MAIN_F, MODELS, PAIRS, PARTS, YEARS,
    claim_row, common_orders, require, stage_order, stages,
)
from r100_text import chapter


BASE = "93a6f6c1580c28f9d4975d51d68599bed40b473f"
R100 = Path("research/hq_reviews/r100")
MANIFEST = R100 / "sol_3.sha256"
STAGES_COLUMNS = ("year", "model", "b", "f", "cash_micro", "after_sales_micro", "value_micro", "rights_micro")
CLAIMS_COLUMNS = ("year", "month", "pair", "low_micro", "high_micro", "status", "v")


def _stamp(value, key):
    if not value:
        return None
    require(date.fromisoformat(value).isoformat() == value, key, "INVALID_DATE")
    return value


def read_tables(root):
    hashes = {}
    for line in (root / MANIFEST).read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        name = Path(path)
        require(name not in hashes and len(digest) == 64, MANIFEST, "INVALID_MANIFEST")
        hashes[name] = digest
    tables = {}
    versions = {}
    for table, ints, amounts in (
        ("end", ("b", "f"), (*PARTS, *CHECKS)),
        ("months", ("month", "transitions"), (*PARTS, "prev_nav_micro")),
    ):
        path = R100 / f"shared/{table}.csv"
        data = (root / path).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        require(digest == hashes.get(path), path, "SHA256_MISMATCH")
        versions[path.as_posix()] = digest
        records = {}
        for raw in csv.DictReader(io.StringIO(data.decode("utf-8")), strict=True):
            require(None not in raw and None not in raw.values(), path, "INVALID_CSV_ROW")
            row = {
                **raw, **{k: int(raw[k]) if raw[k] else None for k in ints},
                **{k: F(raw[k]) if raw[k] else None for k in amounts},
            }
            year, model = row["year"], row["model"]
            require(year in YEARS and model in MODELS, path, "UNEXPECTED_BOOK")
            if table == "end":
                key = year, model, row["b"], row["f"]
                require(row["b"] in BPS and row["f"] in FEES, key, "UNEXPECTED_EXIT_RATE")
                row["date"] = _stamp(row["date"], key)
                require(row["date"] is None or row["date"] == f"{year}-12-31", key, "INVALID_END_DATE")
            else:
                month = row["month"]
                key = year, model, month
                require(month in range(1, 13), key, "INVALID_MONTH_NUMBER")
                row["date"] = _stamp(row["date"], key)
                row["prev_date"] = _stamp(row["prev_date"], key)
                require(row["date"] is None or row["date"][:7] == f"{year}-{month:02d}", key, "INVALID_MONTH_DATE")
            require(key not in records, key, "DUPLICATE_INPUT_KEY")
            records[key] = row
        tables[table] = records
    return tables, versions


def _check_boundaries(key, raw, prior):
    year, _, month = key
    check = {
        "prev_date": f"{int(year)-1}-12-31" if month == 1 else prior.get("date"),
        "prev_nav_micro": 100_000_000_000 if month == 1 else prior.get("nav_micro"),
    }
    for field, value in check.items():
        require(value is None or raw[field] is None or raw[field] == value, key,
                f"MONTH_BOUNDARY_MISMATCH/{field}")
    old_count, new_count = prior.get("transitions"), raw.get("transitions")
    require(new_count is None or (new_count > 0 and (old_count is None or new_count > old_count)),
            key, "NONINCREASING_TRANSITION_COUNT")


def _stage_rows(inputs, issues):
    endings, monthly, reference = {}, {}, {}
    for year in YEARS:
        for model in MODELS:
            for n in range(1, 13):
                k = year, model, n
                raw = inputs["months"].get(k)
                key = {"year": year, "model": model, "month": n}
                try:
                    if raw is not None:
                        _check_boundaries(k, raw, inputs["months"].get((year, model, n - 1), {}))
                    monthly[k] = stages(key, raw, MAIN_B, MAIN_F)
                except InputIssue as e:
                    issues.append({**e.record, **key})
                    monthly[k] = stages(key, None, MAIN_B, MAIN_F)
                if monthly[k]["status"] == "UNKNOWN" or monthly[k]["date"] is None:
                    issues.append({"status": "UNKNOWN", **key, "table": "months", "reason": monthly[k]["reason"]
                                   or "MISSING_DATE"})
                if n == 12 and raw is not None and monthly[k]["date"] is not None:
                    reference[year, model] = {field: raw[field] for field in ("date", *PARTS) if raw[field] is not None}
            for b in BPS:
                for f in FEES:
                    k = year, model, b, f
                    raw = inputs["end"].get(k)
                    key = {"year": year, "model": model}
                    try:
                        if raw is not None:
                            expected = reference.setdefault((year, model), {})
                            for field in ("date", *PARTS):
                                if raw[field] is not None:
                                    require(raw[field] == expected.get(field, raw[field]), k,
                                            f"END_SNAPSHOT_MISMATCH/{field}")
                            result = stages(key, raw, b, f)
                            for field in ("date", *PARTS):
                                if raw[field] is not None:
                                    expected.setdefault(field, raw[field])
                        else:
                            result = stages(key, None, b, f)
                    except InputIssue as e:
                        issues.append({**e.record, **key, "b": b, "f": f})
                        result = stages(key, None, b, f)
                    endings[k] = result
                    if result["status"] == "UNKNOWN" or result["date"] is None:
                        issues.append({"status": "UNKNOWN", **key, "b": b, "f": f, "table": "end",
                                       "reason": result["reason"] or "MISSING_DATE"})
    return endings, monthly


def _comparable(key, left, right, issues):
    if left["date"] is None or right["date"] is None:
        return None
    if left["date"] != right["date"]:
        issues.append({"status": "STOP", **key, "reason": "DIFFERENT_BOOK_DATES"})
        return None
    return left["date"]


def _comparisons(endings, monthly, issues):
    orders, claims, common = [], [], []
    for year in YEARS:
        for l, r in PAIRS:
            key = {"year": year, "pair": f"{l}-{r}"}
            for b in BPS:
                for f in FEES:
                    left, right = (endings[year, m, b, f] for m in (l, r))
                    same_date = _comparable({**key, "b": b, "f": f}, left, right, issues)
                    if same_date is None:
                        left = right = stages({}, None, b, f)
                    result = {**stage_order(key, left, right, b, f), "date": same_date}
                    if same_date is None:
                        result["reason"] = "BOOK_DATE_COMPARISON_UNKNOWN"
                    orders.append(result)
        for month in range(1, 13):
            by_model = {m: monthly[year, m, month] for m in MODELS}
            rows = []
            for l, r in PAIRS:
                left, right = (by_model[m] for m in (l, r))
                key = {"year": year, "month": month, "pair": f"{l}-{r}"}
                same_date = _comparable(key, left, right, issues)
                if same_date is None:
                    left = right = stages({}, None, MAIN_B, MAIN_F)
                row = claim_row(key, left, right, same_date)
                if same_date is None:
                    row["reason"] = "BOOK_DATE_COMPARISON_UNKNOWN"
                rows.append(row)
            claims.extend(rows)
            dates = {book["date"] for book in by_model.values()}
            stamp = dates.pop() if len(dates) == 1 else None
            if stamp is None:
                by_model = {m: stages({}, None, MAIN_B, MAIN_F) for m in MODELS}
            common.extend(common_orders({"year": year, "month": month, "date": stamp}, by_model, rows))
    return orders, claims, common


def _plain(value):
    if isinstance(value, F):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, ".12f")
    return value


def _json_value(value):
    if isinstance(value, (F, Decimal)):
        return _plain(value)
    raise TypeError(type(value).__name__)


def _write(out, name, rows, header=None):
    if not rows and header is None:
        return
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]) if rows else header, lineterminator="\n")
        w.writeheader()
        w.writerows({k: _plain(v) for k, v in row.items()} for row in rows)


def findings(stages_rows, month_rows, orders, claims, ranks):
    stage_moves = {k: dict(sorted(Counter(r[k] for r in orders).items()))
                   for k in ("cash_to_after_sales", "after_sales_to_value", "nav_to_value")}
    base_ends = [r for r in stages_rows if (r["b"], r["f"]) == (0, 0)]
    roots = [r for r in claims if r["status"] == "ROOT"]
    zero_slope = [r for r in claims if r["zero_rights_gap"] == 1]
    absolute_max = max((r for r in claims if r["max_full_assumption_error_micro"] is not None),
                       key=lambda r: r["max_full_assumption_error_micro"], default=None)
    widest_value = max((r for r in claims if r["low_micro"] is not None),
                       key=lambda r: max(abs(r["low_micro"]), abs(r["high_micro"])), default=None)

    leader_changes = []
    for year, month in sorted({(r["year"], r["month"]) for r in roots}):
        rows = [r for r in ranks if (r["year"], r["month"]) == (year, month)]
        if any(r["status"] == "UNKNOWN" for r in rows):
            continue
        lead = list(dict.fromkeys(r["leaders"] for r in rows if "=" not in r["leaders"]))
        if len(lead) > 1:
            leader_changes.append({"year": year, "month": month, "date": rows[0]["date"], "leaders": lead})
    return {
        "stage_rows": len(stages_rows), "end_pair_rows": len(orders), "claim_rows": len(claims),
        "monthly_book_rows": len(month_rows), "monthly_dates": len({(r["year"], r["month"]) for r in month_rows
                                                                  if r["date"] is not None}),
        "common_order_rows": len(ranks), "stage_moves": stage_moves,
        "cash_stage_flip_pairs_by_year": {
            year: sorted({r["pair"] for r in orders if r["year"] == year and r["cash_to_after_sales"] == "FLIP"})
            for year in YEARS
        },
        "end_stage_ties": {k: sum(r[k] == "EQ" for r in orders)
                           for k in ("nav_sign", "cash_sign", "after_sales_sign", "value_sign")},
        "end_zero_sales": sum(r["sales_micro"] == 0 for r in base_ends),
        "monthly_zero_sales": sum(r["sales_micro"] == 0 for r in month_rows),
        "monthly_zero_stock": sum(r["stocks_micro"] == 0 for r in month_rows),
        "monthly_zero_rights": sum(r["rights_micro"] == 0 for r in month_rows),
        "claim_statuses": dict(sorted(Counter(r["status"] for r in claims).items())),
        "zero_gap_v0": sum(r["zero_gap_v0"] == 1 for r in claims),
        "zero_rights_gap": len(zero_slope), "two_zero_rights": sum(r["both_rights_zero"] == 1 for r in claims),
        "zero_slope_rows": [{k: r[k] for k in ("year", "month", "pair", "date", "left_rights_micro",
                                             "right_rights_micro", "gap_v0_micro", "status")} for r in zero_slope],
        "roots": roots, "strict_claim_flips": sum(r["order_change"] == "FLIP" for r in claims),
        "largest_full_assumption_error": absolute_max, "largest_absolute_gap": widest_value,
        "leader_changes": leader_changes,
    }


def main(root, out):
    out.mkdir(parents=True, exist_ok=True)
    endings, monthly, orders, claims, common, issues, versions = {}, {}, [], [], [], [], {}
    try:
        inputs, versions = read_tables(root)
    except FileNotFoundError as e:
        issues.append({"status": "UNKNOWN", "key": Path(e.filename).name, "reason": "PINNED_INPUT_MISSING"})
    except InputIssue as e:
        issues.append(e.record)
    except (ValueError, KeyError, ZeroDivisionError, csv.Error, UnicodeError) as e:
        issues.append({"status": "STOP", "key": "AUTHORIZED_INPUTS", "reason": type(e).__name__})
    else:
        endings, monthly = _stage_rows(inputs, issues)
        orders, claims, common = _comparisons(endings, monthly, issues)

    end_rows, month_rows = list(endings.values()), list(monthly.values())
    _write(out, "stages", end_rows, STAGES_COLUMNS)
    _write(out, "stage_order", orders)
    _write(out, "claims", claims, CLAIMS_COLUMNS)
    _write(out, "monthly_stages", month_rows)
    _write(out, "common_orders", common)
    facts = findings(end_rows, month_rows, orders, claims, common)
    status = "STOP" if any(r["status"] == "STOP" for r in issues) else "UNKNOWN" if issues else "OK"
    payload = {
        "role": "sol_3", "status": status, "base_commit": BASE, "input_sha256": versions, "findings": facts,
        "scope_status": {"actual_receipt": "UNKNOWN", "available_cash": "UNKNOWN",
                         "strict_S01": "UNKNOWN", "annual_scenario_risk": "UNKNOWN", "new_trading": "STOP"},
        "issues": issues,
    }
    (out / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_value) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(chapter(end_rows, orders, claims, common, facts, issues), encoding="utf-8")
    return 2 if status == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
