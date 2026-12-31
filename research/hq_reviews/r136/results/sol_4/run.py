"""Один проход пяти тарифов с последующей записью агрегатов"""

import csv
import json
import re
import sys
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r136 import feed
from r136.results.sol_4.api import TOL
from r136.results.sol_4.calc import describe, on_signal
from r136.results.sol_4.report import section
from r136.results.sol_4.summary import Means, cost_rows, stress_rows, tariff_rows

BASE_SHA = "09c5d678ead7da2c20912a6fadd9a5942f9cd3cb"
TABLES = {
    "strict_tariffs": "tariffs.csv", "late_tariff_counts": "late_counts.csv",
    "stress_counts": "stress_counts.csv", "paired_pass_counts": "paired_pass_counts.csv",
    "feasible_costs": "feasible_costs.csv",
}


def read_trials(data):
    """Сгруппировать тарифы на одной дате и заморозить исходное состояние"""
    strict, late, stops = [], [], []
    cursor = iter(feed.walk(data, on_signal, rates=feed.RATES))
    try:
        for day in feed.DAYS:
            chain = {}
            anchor = None
            for rate in feed.RATES:
                s, decision, actual = next(cursor)
                if (s["day"], s["t"]) != (day, rate):
                    raise ValueError("TARIFF_CALENDAR")
                state = s["end"], s["ready"], tuple(s["c"]), s["e"], tuple(s["x"])
                if anchor is not None and state != anchor:
                    raise ValueError("TARIFF_STARTING_STATE")
                anchor = state
                chain[rate] = describe(s, decision, actual)
            (strict if chain[feed.BASE]["end"] <= feed.STRICT_END else late).append(chain)
        if next(cursor, None) is not None:
            raise ValueError("EXTRA_TRIAL")
    except (ValueError, StopIteration, KeyError, TypeError, OSError, EOFError) as error:
        detail = str(error)
        reason = detail if re.fullmatch(r"[A-Z][A-Z_]{2,64}", detail) else type(error).__name__
        stops.append({"status": "STOP", "reason": reason, "completed_signal_dates": len(strict) + len(late)})
    return strict, late, stops


def summarize(strict, late, stops):
    amounts = Means()
    rates, late_counts = tariff_rows(strict, late, amounts)
    a, b = [m[feed.BASE] for m in strict], [m[feed.BASE] for m in late]
    early_stress, early_paired = stress_rows("strict", a)
    late_stress, late_paired = stress_rows("late", b)
    direct = [row for row in early_stress if row["shift_bp"] == 10]
    return {
        "status": "STOP" if stops else "OK",
        "base_sha": BASE_SHA,
        "scope": {
            "signals": len(strict) + len(late),
            "ready": sum(m["ready"] for m in a + b),
            "strict_signals": len(strict),
            "strict_ready": sum(m["ready"] for m in a),
        },
        "baseline_rate_bp": 10,
        "strict_tariffs": rates,
        "late_tariff_counts": late_counts,
        "stress_counts": early_stress + late_stress,
        "paired_pass_counts": early_paired + late_paired,
        "feasible_costs": cost_rows(a, amounts),
        "checks": {
            "strict_direct_cash_reconstructions_10_bp": len(a) * len(feed.RULES),
            "strict_direct_borderline_10_bp": sum(r["direct_borderline_10_bp"] for r in direct),
            "strict_direct_disagreements_10_bp": sum(r["direct_disagreements_10_bp"] for r in direct),
        },
        "stops": stops,
        "restrictions": {"trading": "STOP", "market_execution": "UNKNOWN", "independent_window": "UNKNOWN"},
    }


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, output, data):
    if not (repo / "research/hq_reviews/r136/CONTRACT.md").is_file() or feed.TOL != TOL:
        raise ValueError("R136_SCOPE")
    output.mkdir(parents=True, exist_ok=False)
    with threadpool_limits(limits=1):
        summary = summarize(*read_trials(data))
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    for key, name in TABLES.items():
        table(output / name, summary[key])
    print(json.dumps({key: summary[key] for key in ("status", "scope", "checks")}, allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO NEW_OUTPUT R136_DATA")
    main(*(Path(value) for value in sys.argv[1:]))
