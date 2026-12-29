"""Повтор статической денежной диагностики на пяти закрепленных таблицах"""

import csv
import hashlib
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r98_cash import DataError, analyze_book, require
from r98_text import chapter


BASE = "ee24c14effe6d0ffd8aee71499e158b8cfa88184"
R98 = Path("research/hq_reviews/r98")
MANIFEST = R98 / "sol_3.sha256"
FIELDS = {
    "years": ("transitions", "nav_micro", "submitted", "recorded"),
    "days": ("nav_micro", "cash_micro", "sales_micro", "rights_micro", "stocks_micro"),
    "packets": ("month", "submitted", "recorded", "cash_micro", "day_cash_micro", "reserve_micro",
                "buy_micro", "sell_micro", "fees_micro"),
    "controls": ("month", "bp", "prior_micro", "buy_extra_micro", "sell_extra_micro",
                 "slack_micro", "limit_conflicts"),
    "domain": (),
}
KEYS = {
    "years": (), "days": ("date",), "packets": ("month",), "controls": ("month", "bp"), "domain": (),
}
BOOKS = tuple((y, m) for y in ("2019", "2020", "2021") for m in ("H", "B", "M"))


def read_tables(root):
    hashes = {}
    for line in (root / MANIFEST).read_text(encoding="utf-8").splitlines():
        digest, raw = line.split()
        name = Path(raw)
        require(name not in hashes and len(digest) == 64, "MANIFEST_BAD_ENTRY")
        hashes[name] = digest
    tables = {}
    versions = {}
    for name, fields in FIELDS.items():
        path = R98 / f"shared/{name}.csv"
        data = (root / path).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        require(digest == hashes.get(path), f"{path} SHA256_MISMATCH")
        versions[path.as_posix()] = digest
        seen = set()
        groups = {k: [] for k in BOOKS}
        reader = csv.DictReader(io.StringIO(data.decode("utf-8")), strict=True)
        for raw in reader:
            require(None not in raw and None not in raw.values(), f"{path} MALFORMED_CSV")
            values = {f: None if f == "slack_micro" and raw[f] == "" else int(raw[f]) for f in fields}
            row = {**raw, **values}
            book = row["year"], row["model"]
            key = (*book, *(row[f] for f in KEYS[name]))
            require(book in groups and key not in seen, f"{path} DUPLICATE_OR_UNEXPECTED_KEY {key}")
            seen.add(key)
            groups[book].append(row)
        tables[name] = groups
    return tables, versions


def _write(out, name, rows, fields=None):
    if not rows and not fields:
        return
    with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _selected_flip(rows, left, right, needed=None):
    witness = [r for r in rows if r[left] and (right is None or bool(r[right]) == needed)]
    return min(witness, key=lambda a: (a["scope"] != "AT", a["signal"], a["year"], a["model"], a["bp"]),
               default=None)


def digest_findings(daily, signals, metrics, traces):
    positive = [r for r in daily if (r["pending_loss_micro"] or 0) > 0]
    early = [r for r in positive if r["scope"] == "BEFORE"]
    selection = ("year", "model", "date", "bp")
    def largest(rows):
        return min(rows, key=lambda r: (-r["pending_loss_micro"], *(r[k] for k in selection)), default=None)

    peak = largest(positive)
    eligible_peak = largest(early)
    next_closes = []
    for r in (peak, eligible_peak):
        if r is None:
            next_closes.append(None)
            continue
        key = (r["year"], r["model"])
        hit = next(t for t in traces if key == (t["year"], t["model"]) and t["first_zero"] is not None
                   and t["execution"] <= r["date"] < t["first_zero"])
        clearance = next(d for d in daily if key == (d["year"], d["model"])
                         and d["date"] == hit["first_zero"] and d["bp"] == r["bp"])
        next_closes.append(clearance)
    flip = {}
    for name in ("ignore_sales", "spend_rights"):
        cases = [r for r in signals if r[f"{name}_false_pass"]]
        flip[name] = {
            "total": len(cases), **{s.lower(): sum(r["scope"] == s for r in cases) for s in ("BEFORE", "AT", "AFTER")},
            "delayed_first_obstacles": sum(
                r["first_counterfactuals_known"] and r["first_obstacle_date"] is not None and
                (r[f"{name}_first_obstacle_date"] is None or r[f"{name}_first_obstacle_date"] > r["first_obstacle_date"])
                for r in metrics
            ),
        }
    findings = {
        "cash_day_rows": len(daily), "signal_rows": len(signals), "book_rate_rows": len(metrics),
        "submitted_orders": sum(t["submitted"] for t in traces),
        "unknown_execution_orders": sum(t["submitted"] - t["recorded"] for t in traces),
        "traced_sales": sum(t["settlement_status"] == "CLEARED" for t in traces),
        "packets_without_recorded_sales": sum(t["settlement_status"] == "NO_RECORDED_SALE" for t in traces),
        "signals_with_different_archived_cash": sum(r["signal_minus_day_cash_micro"] != 0 for r in signals if r["bp"] == 0),
        "premature_book_days": len({tuple(r[k] for k in ("year", "model", "date")) for r in positive}),
        "premature_day_rate_rows": len(positive), "premature_before_obstacle_rows": len(early),
        "premature_before_obstacle_book_days": len({tuple(r[k] for k in ("year", "model", "date")) for r in early}),
        "peaks": {"all": peak, "before_obstacle": eligible_peak,
                  "all_clearance_close": next_closes[0], "before_clearance_close": next_closes[1]},
        "false_pass": flip,
        "both_errors_false_pass": sum(r["ignore_sales_false_pass"] == r["spend_rights_false_pass"] == 1
                                      for r in signals),
        "signal_witnesses": {
            "both_errors": _selected_flip(signals, "ignore_sales_false_pass", "spend_rights_false_pass", True),
            "ignore_sales_only": _selected_flip(signals, "ignore_sales_false_pass", "spend_rights_false_pass", False),
            "spend_rights_only": _selected_flip(signals, "spend_rights_false_pass", "ignore_sales_false_pass", False),
        },
    }
    unknown_days = sum(r["cash_decomposition_status"] == "UNKNOWN" for r in daily)
    unknown_signals = sum(r["cash_status"] == "UNKNOWN" for r in signals)
    if unknown_days or unknown_signals:
        findings["comparison_coverage"] = {
            "daily_status": "UNKNOWN" if unknown_days else "OK",
            "signal_status": "UNKNOWN" if unknown_signals else "OK",
            "unknown_day_rate_rows": unknown_days,
            "unknown_signal_rate_rows": unknown_signals,
        }
    return findings


def main(root, out):
    out.mkdir(parents=True, exist_ok=True)
    daily, signals, trace, metrics, issues = [], [], [], [], []
    versions = {}
    try:
        data, versions = read_tables(root)
    except FileNotFoundError as e:
        issues.append({"status": "UNKNOWN", "key": Path(e.filename).name, "reason": "MISSING_PINNED_INPUT"})
    except (DataError, KeyError, ValueError, UnicodeError, csv.Error) as e:
        issues.append({"status": "STOP", "key": "AUTHORIZED_INPUTS",
                       "reason": str(e) if isinstance(e, DataError) else type(e).__name__})
    else:
        for y, model in BOOKS:
            book = y, model
            key = {"year": y, "model": model}
            try:
                year, = data["years"][book]
                domain, = data["domain"][book]
                domain = {**domain, "last_bp": Fraction(domain["last_bp"]) if domain["last_bp"] else None}
                d, s, t, m = analyze_book(key, sorted(data["days"][book], key=lambda a: a["date"]),
                                          sorted(data["packets"][book], key=lambda a: a["month"]),
                                          {(r["month"], r["bp"]): r for r in data["controls"][book]}, domain, year)
            except (DataError, ValueError) as e:
                issues.append({"status": "STOP", **key,
                               "reason": str(e) if isinstance(e, DataError) else "MISSING_OR_INVALID_BOOK_RECORD"})
                continue
            daily.extend(d)
            signals.extend(s)
            trace.extend(t)
            metrics.extend(m)
            issues.extend({"status": "UNKNOWN", "year": y, "model": model, "month": row["month"],
                           "reason": row["reason"]} for row in t if row["settlement_status"] == "UNKNOWN")
            unknown_signals = {(row["signal"], row["cash_status_reason"]) for row in s
                               if row["cash_status"] == "UNKNOWN"}
            issues.extend({"status": "UNKNOWN", "year": y, "model": model, "signal": signal, "reason": reason}
                          for signal, reason in sorted(unknown_signals))
    _write(out, "cash_days", daily, None if daily else
           ("year", "model", "date", "bp", "buy_extra_micro", "cleared_loss_micro", "pending_loss_micro",
            "cash_loss_micro", "nav_loss_micro"))
    _write(out, "signals", signals, None if signals else
           ("year", "model", "month", "bp", "slack_micro", "ignore_sales_micro", "spend_rights_micro"))
    _write(out, "settlements", trace)
    _write(out, "by_rate", metrics)
    facts = digest_findings(daily, signals, metrics, trace)
    status = "STOP" if any(r["status"] == "STOP" for r in issues) else "UNKNOWN" if issues else "OK"
    payload = {
        "role": "sol_3", "status": status, "base_commit": BASE, "input_sha256": versions,
        "findings": facts, "issues": issues, "scope_status": {
            "actual_intraday_settlement": "UNKNOWN", "actual_spendable_cash": "UNKNOWN",
            "adaptive_portfolio_result": "UNKNOWN", "market_replay": "STOP",
        },
    }
    (out / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(chapter(facts, issues), encoding="utf-8")
    return 2 if status == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
