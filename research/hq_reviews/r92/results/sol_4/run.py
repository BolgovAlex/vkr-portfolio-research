"""Воспроизводимые таблицы независимых проб Sol 4"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import summarize
from r92_sol4_limits import weighted
from probes import YEARS, collect
from report import section

BASE_SHA = "45da48ac303cf52d4e5d027746779ead123d7046"
MANIFEST = Path("research/hq_reviews/r92/sol_4.sha256")


def relation(abs_i, abs_j, bp_i, bp_j):
    if any(v is None for v in (abs_i, abs_j, bp_i, bp_j)):
        return "UNKNOWN"
    cents = abs_i - abs_j
    basis = Fraction(bp_i) - Fraction(bp_j)
    if cents == 0 and basis != 0:
        return "CENT_TIE_BROKEN"
    if basis == 0 and cents != 0:
        return "BP_TIE"
    return "STRICT_REVERSAL" if cents * basis < 0 else "SAME"


def pair_rows(base):
    groups = defaultdict(list)
    for row in base:
        if row["side"] == "buy" and not row["required_exit"]:
            groups[row["year"], row["signal"], row["date"]].append(row)
    for (year, signal, date), records in sorted(groups.items()):
        for i, j in combinations(sorted(records, key=lambda row: row["security_id"]), 2):
            c_i, c_j = (row.get("adverse_close_cents") for row in (i, j))
            b_i, b_j = (row.get("adverse_close_bp_from_signal") for row in (i, j))
            f_i, f_j = (row.get("first_reject_cents_from_signal") for row in (i, j))
            p_i, p_j = (row.get("first_reject_bp_from_signal") for row in (i, j))
            yield {
                "year": year, "signal": signal, "date": date, "left": i["security_id"], "right": j["security_id"],
                "left_mark_cents": i.get("signal_mark_cents"), "right_mark_cents": j.get("signal_mark_cents"),
                "left_drift_cents": c_i, "right_drift_cents": c_j, "left_drift_bp": b_i, "right_drift_bp": b_j,
                "drift_relation": relation(c_i, c_j, b_i, b_j),
                "left_refusal_cents": f_i, "right_refusal_cents": f_j, "left_refusal_bp": p_i, "right_refusal_bp": p_j,
                "refusal_relation": relation(f_i, f_j, p_i, p_j),
            }


def weighted_rows(base):
    for year in (*YEARS, "ALL"):
        for universe in ("ACTIVE_BASELINE", "REQUIRED_EXIT_BASELINE"):
            selected = [r for r in base if (r["year"] == year or year == "ALL")
                        and r["required_exit"] == (universe == "REQUIRED_EXIT_BASELINE")]
            for side, sums in weighted(selected).items():
                yield {"year": year, "universe": universe, "side": side, **sums}


def range_exact(rows, key):
    values = [Fraction(r[key]) for r in rows if r.get(key) is not None]
    return {"minimum": str(min(values)), "maximum": str(max(values))} if values else {"minimum": None, "maximum": None}


def make_summary(root, probes, marks, pairs, base, paths):
    active_buy = [r for r in base if r["side"] == "buy" and not r["required_exit"]]
    return {
        "base_sha": BASE_SHA,
        "manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "country": "US",
        "scope": "SYNTHETIC_ISOLATED",
        "market_execution": "UNKNOWN",
        "market_admission": "STOP",
        "calendar_signals": len(marks),
        "signal_marks_checked": sum(r["known_signal_marks"] for r in marks),
        "mark_intersection_checks": sum(r["matches_on_prior_close_intersection"] for r in marks),
        "probes": len(probes),
        "probe_statuses": dict(Counter(r["status"] for r in probes)),
        "adapter_statuses": dict(Counter(r["adapter_status"] for r in probes)),
        "full_adapter_rows": sum(r["scope"] == "R83_CLOSE" for r in probes),
        "opening_sale_limit_only": sum(r["scope"] == "LIMIT_ONLY_INITIAL_SALE" for r in probes),
        "baseline_active_per_side": {
            side: sum(r["side"] == side and not r["required_exit"] for r in base) for side in ("buy", "sell")
        },
        "mandatory_exit_cases": sum(r["required_exit"] for r in base),
        "mandatory_exit_blockers": sum(r["blocks_next_decision"] is True for r in probes),
        "mandatory_exit_inside_calendar": sum(r.get("next_decision_status") == "STOP" for r in probes),
        "mandatory_exit_outside_calendar": sum(r.get("next_decision_status") == "OUTSIDE" for r in probes),
        "mandatory_exit_missing": sum(r["required_exit"] and r["variant"] == "MISSING_CLOSE"
                                      and r["status"] == "UNKNOWN" for r in probes),
        "pairs": len(pairs),
        "pair_relation_counts": {
            year: {label: dict(Counter(r[label] for r in pairs if r["year"] == year or year == "ALL"))
                   for label in ("drift_relation", "refusal_relation")} for year in (*YEARS, "ALL")
        },
        "ranges": {key: range_exact(active_buy, key) for key in
                   ("signal_mark_cents", "adverse_close_cents", "rounding_vs_500_bp",
                    "first_reject_bp_from_signal", "first_reject_vs_500_bp")},
        "prefix_statuses": dict(Counter(r["status"] for r in paths)),
    }


def _csv(out, name, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _json(out, name, value):
    (out / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    probes, marks, inputs = collect(root)
    base = [r for r in probes if r["variant"] == "BASELINE"]
    pair_values = list(pair_rows(base))
    weights = list(weighted_rows(base))
    refusals = [r for r in probes if r["status"] in {"LIMIT_REJECT", "UNKNOWN", "STOP"}
                or r["adapter_status"] in {"UNKNOWN", "STOP"}]
    paths = [summarize(path) for path in inputs]
    report = make_summary(root, probes, marks, pair_values, base, paths)
    text = section(report, probes, pair_values, weights)
    out.mkdir()
    for name, rows in (("probes", probes), ("refusals", refusals), ("mark_checks", marks),
                       ("pairs", pair_values), ("weighted", weights)):
        _csv(out, name, rows)
    _json(out, "summary", report)
    _json(out, "prefix_analysis", paths)
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, FileNotFoundError) as error:
        raise SystemExit(f"STOP: {error}") from error
