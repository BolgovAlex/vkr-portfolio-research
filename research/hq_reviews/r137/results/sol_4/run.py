"""Один проход на готовых пакетах R137, только открытые агрегаты"""

import csv
import json
import re
import sys
from itertools import product
from math import fsum
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r137 import feed
from r137.results.sol_4.api import FEE, SHIFT, TOL
from r137.results.sol_4.calc import on_signal
from r137.results.sol_4.example import example
from r137.results.sol_4.report import section

BASE = "e7011e738fddfb1b7dc1547a632ff8add86197e9"
GROUPS = tuple(product(("robust", *(n for n in feed.RULES if n != "robust")), feed.MODES, feed.METHODS))
MIN_SUPPORT = 5


class Means:
    """Скрыть малые вклады и малое дополнение к уже раскрытой средней"""

    def __init__(self):
        self.released = []

    def add(self, values, units):
        observed = sum(x is not None for x in values)
        support = sum(x is not None and abs(x) > TOL for x in values)
        if support < MIN_SUPPORT:
            return None, support
        vector = tuple(0.0 if x is None else x for x in values)
        for previous, n in self.released:
            difference = sum(abs(a - b) > TOL for a, b in zip(vector, previous, strict=True))
            normalized = sum(abs(n * a - observed * b) > TOL * max(n, observed)
                             for a, b in zip(vector, previous, strict=True))
            if 0 < difference < MIN_SUPPORT or 0 < normalized < MIN_SUPPORT:
                return None, support
        self.released.append((vector, observed))
        return round(units * fsum(vector) / observed, 8), support


def read_flow(data):
    strict, late, stops = [], [], []
    try:
        tape = feed.walk(data, on_signal)
        for day, (s, prepared, _) in zip(feed.DAYS, tape, strict=True):
            if s["day"] != day or prepared.keys() != set(GROUPS):
                raise ValueError("PACKAGE_CALENDAR_OR_GROUPS")
            (strict if s["end"] <= feed.STRICT_END else late).append((s["ready"], prepared))
    except (ValueError, KeyError, TypeError, OSError, EOFError) as error:
        detail = str(error)
        reason = detail if re.fullmatch(r"[A-Z][A-Z_]{2,64}", detail) else type(error).__name__
        stops.append({"status": "STOP", "reason": reason, "completed_signals": len(strict) + len(late)})
    return strict, late, stops


def counts(combo, dates):
    name, mode, method = combo
    all_points = [data[combo] for _, data in dates]
    active = [data[combo] for ready, data in dates if ready and data[combo]["traded"]]
    result = {
        "target": name, "mode": mode, "method": method, "signals": len(dates),
        "traded_signals": sum(p["traded"] for p in all_points),
        "ready_traded_signals": len(active),
        "exact_at_design": sum(p["exact_pass"] for p in all_points),
        "tolerance_only_at_design": sum(p["tolerance_only"] for p in all_points),
        "roundoff_sign_disagreements_at_design": sum(p["roundoff_disagreement"] for p in all_points),
        "active_design_boundary": sum(p["threshold_at_design"] for p in active),
        "active_headroom_above_design_tolerance": sum(p["ahead_of_design"] for p in active),
        "active_cash_binding": sum(p["binding"] == ("cash",) for p in active),
        "active_total_weight_binding": sum(p["binding"] == ("total_weight",) for p in active),
        "active_issue_weight_binding": sum(p["binding"] == ("issue_weight",) for p in active),
        "active_binding_ties": sum(len(p["binding"]) > 1 for p in active),
        "active_no_binding_below_cap": sum(not p["binding"] for p in active),
    }
    return result


def summarize(strict, late, stops):
    marked, thresholds = Means(), Means()
    strict_rows, late_rows = [], []
    for key in GROUPS:
        row = counts(key, strict)
        for field in ("buys", "linked_sales", "forced_sales", "sales"):
            values = [point[key][field] for _, point in strict]
            out = "mean_" + field + "_pct_of_capital"
            row[out], row[out + "_nonzero_dates"] = marked.add(values, 100)
        for field in ("cash_limit", "total_limit", "issue_limit", "joint_limit"):
            values = [data[key][field] if ready and data[key]["traded"] else None for ready, data in strict]
            out = "mean_" + field + "_bp_of_price"
            row[out], row[out + "_nonzero_dates"] = thresholds.add(values, 10_000)
        strict_rows.append(row)
        late_rows.append(counts(key, late))
    return {
        "status": "STOP" if stops else "OK", "base_sha": BASE,
        "scope": {
            "signals": len(strict) + len(late), "ready": sum(ok for ok, _ in strict + late),
            "strict_signals": len(strict), "strict_ready": sum(ok for ok, _ in strict),
        },
        "design_shift_bp": round(SHIFT * 10_000), "one_side_fee_bp": round(FEE * 10_000),
        "strict": strict_rows, "late_counts": late_rows, "example": example(),
        "checks": {
            "strict_direct_package_checks": len(strict) * len(GROUPS),
            "strict_design_tolerance_only": sum(r["tolerance_only_at_design"] for r in strict_rows),
            "strict_roundoff_sign_disagreements": sum(r["roundoff_sign_disagreements_at_design"] for r in strict_rows),
        },
        "stops": stops,
        "restrictions": {"trading": "STOP", "market_execution": "UNKNOWN", "share_quantities": "UNKNOWN"},
    }


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, output, data):
    if not (repo / "research/hq_reviews/r137/CONTRACT.md").is_file() or (
        (feed.FEE, feed.SHIFT, feed.TOL) != (FEE, SHIFT, TOL)
    ):
        raise ValueError("R137_SCOPE")
    output.mkdir(parents=True, exist_ok=False)
    with threadpool_limits(limits=1):
        output_data = summarize(*read_flow(data))
    (output / "summary.json").write_text(
        json.dumps(output_data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    table(output / "limits.csv", output_data["strict"])
    table(output / "late_counts.csv", output_data["late_counts"])
    table(output / "example.csv", output_data["example"]["orders"])
    (output / "section.md").write_text(section(output_data), encoding="utf-8")
    print(json.dumps({key: output_data[key] for key in ("status", "scope", "checks")}, allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO NEW_OUTPUT R137_DATA")
    main(*(Path(value) for value in sys.argv[1:]))
