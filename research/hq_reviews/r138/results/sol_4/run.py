"""Один номинальный проход R138, без восстановления прошлых проводок"""

import csv
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r138 import feed
from r138.results.sol_4.api import BUY, SELL, V
from r138.results.sol_4.example import example
from r138.results.sol_4.metrics import assess, counts, differences
from r138.results.sol_4.report import section

BASE = "244ba3a83c19811927866882d5c24900c715de32"
NOMINAL_FIRST = "2010-07-30"


def read_trials(data):
    strict, late, stops = [], [], []
    dates = feed.DAYS[feed.DAYS.index(NOMINAL_FIRST):]
    closes = (*dates[1:], "2021-12-31")
    try:
        tape = feed.nominal(data)
        for day, close, u in zip(dates, closes, tape, strict=True):
            if (u["day"], u["end"]) != (day, close):
                raise ValueError("NOMINAL_CALENDAR")
            (strict if close <= feed.STRICT_END else late).append(assess(u))
    except (ValueError, KeyError, TypeError, OSError, EOFError, ZeroDivisionError) as error:
        detail = str(error)
        reason = detail if re.fullmatch(r"[A-Z][A-Z_]{2,64}", detail) else type(error).__name__
        stops.append({"status": "STOP", "reason": reason, "completed_signals": len(strict) + len(late)})
    return strict, late, stops


def summarize(strict, late, stops):
    main, tail = counts(strict), counts(late)
    failures = [r["price_complete"] - r["safe_pass"] for r in (main, tail)]
    if any(failures):
        stops.append({
            "status": "STOP", "reason": "SAFE_PACKAGE_VIOLATION",
            "strict_failed_packages": failures[0], "late_failed_packages": failures[1],
        })
    verdict = "STOP" if stops else "OK" if main["either_linked_order_dates"] else "UNKNOWN"
    return {
        "status": verdict, "base_sha": BASE,
        "scope": {
            "signals": main["signals"] + tail["signals"], "ready": main["ready"] + tail["ready"],
            "strict_signals": main["signals"], "strict_ready": main["ready"],
        },
        "strict": main, "late_counts": tail,
        "strict_differences": differences(strict), "late_differences": differences(late, late=True),
        "example": example(),
        "checks": {"strict_exact_ledger_identities": 2 * main["price_complete"]},
        "stops": stops,
        "restrictions": {"trading": "STOP", "price_before_signal": "UNKNOWN", "market_execution": "UNKNOWN"},
    }


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, output, data):
    fee, shift = Fraction(str(feed.FEE)), Fraction(str(feed.SHIFT))
    if not (repo / "research/hq_reviews/r138/CONTRACT.md").is_file() or (
        feed.V != V or BUY != (1 + fee) * (1 + shift) - 1 or SELL != 1 - (1 - fee) * (1 - shift)
    ):
        raise ValueError("R138_SCOPE")
    output.mkdir(parents=True, exist_ok=False)
    with threadpool_limits(limits=1):
        result = summarize(*read_trials(data))
    (output / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    table(output / "coverage.csv", [
        {"period": "strict", **result["strict"]}, {"period": "late", **result["late_counts"]},
    ])
    table(output / "strict_differences.csv", [
        {"metric": name, **stats} for name, stats in result["strict_differences"].items()
    ])
    table(output / "late_differences.csv", [
        {"metric": name, **stats} for name, stats in result["late_differences"].items()
    ])
    table(output / "example.csv", result["example"]["orders"])
    (output / "section.md").write_text(section(result), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("status", "scope", "checks")}, allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO NEW_OUTPUT R138_DATA")
    main(*(Path(value) for value in sys.argv[1:]))
