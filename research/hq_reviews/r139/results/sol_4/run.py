"""Один проход по готовым кандидатам и выдача открытых счетчиков"""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r139 import feed
from r139.results.sol_4.api import ticket
from r139.results.sol_4.app import file_result
from r139.results.sol_4.report import section

WINDOWS = ("strict", "late")
GROUPS = ("complete", "new", "old")
COUNT_FIELDS = (
    "signals", "ready", "orders", "empty", "stop", "buys", "sells",
    "new_without_price", "old_without_price", "skipped_buys", "frozen_old",
)
CAP_FIELDS = ("considered", "limited", "zeroed", "limited_with_orders")


class AuditError(ValueError):
    """Проверка с открытым кодом ошибки"""


def cap_effect(s):
    """Сравнить четвертый предел с минимумом трех исходных пределов"""
    cap = s["cost_cap"]
    if cap is None:
        return False, False, False
    need = feed.total(
        max(feed.Z, min(s["w"][i], feed.ONE * s["A0"]) - s["k"][i]) for i in s["known"]
    )
    before = min(need, s["K"] - s["H"], s["C"] / (1 + feed.BUY))
    limited = cap < before
    return True, limited, limited and cap == 0


def checked_tickets(s):
    result = {mode: ticket(s, mode) for mode in feed.MODES}
    # На общей ценовой поддержке смена режима не меняет заявки
    if s["group"] == "complete" and result["complete"] != result["skip"]:
        raise AuditError("COMPLETE_SKIP_MISMATCH")
    if s["group"] != "old" and result["skip"] != result["lock"]:
        raise AuditError("SKIP_LOCK_MISMATCH")
    if result["lock"]["status"] != "STOP":
        delta = result["lock"]["delta"]
        if not all(feed.checks(s).values()) or any(delta[i] for i in (*s["held"], *s["skipped"])):
            raise AuditError("ADMITTED_PACKET_BREACH")
    return result


def group_counts(stat, s, tickets):
    for mode, t in tickets.items():
        counts = stat[mode]
        status = t["status"]
        admitted = status != "STOP"
        counts.update({
            "signals": 1, "ready": int(s["ready"]), status.lower(): 1,
            "buys": t["buys"], "sells": t["sells"],
            "new_without_price": len(s["skipped"]), "old_without_price": len(s["held"]),
            "skipped_buys": len(s["skipped"]) if admitted else 0,
            "frozen_old": len(s["held"]) if admitted else 0,
        })


def study(rows, transitions):
    by_group = {
        (window, group): {mode: Counter() for mode in feed.MODES}
        for window in WINDOWS for group in GROUPS
    }
    by_cap = {window: Counter() for window in WINDOWS}
    scope = dict(signals=0, ready=0, strict_signals=0, strict_ready=0)
    status, reason = "OK", None
    try:
        for expected, s in zip(transitions, rows, strict=True):
            if (s["day"], s["end"]) != expected:
                raise AuditError("CALENDAR_MISMATCH")
            window = "strict" if s["end"] <= feed.STRICT_END else "late"
            tickets = checked_tickets(s)
            considered, limited, zeroed = cap_effect(s)
            group_counts(by_group[window, s["group"]], s, tickets)
            by_cap[window].update({
                "considered": int(considered), "limited": int(limited), "zeroed": int(zeroed),
                "limited_with_orders": int(limited and tickets["lock"]["status"] == "ORDERS"),
            })
            scope["signals"] += 1
            scope["ready"] += int(s["ready"])
            if window == "strict":
                scope["strict_signals"] += 1
                scope["strict_ready"] += int(s["ready"])
    except AuditError as exc:
        status, reason = "STOP", str(exc)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except (ValueError, KeyError):
        status, reason = "STOP", "INPUT_CONTRACT"

    records = [
        {"window": window, "group": group, "mode": mode}
        | {field: counters[field] for field in COUNT_FIELDS}
        for (window, group), modes in by_group.items() for mode, counters in modes.items()
    ]
    limits = [
        {"window": window} | {field: counters[field] for field in CAP_FIELDS}
        for window, counters in by_cap.items()
    ]
    strict_old = by_group["strict", "old"]["lock"]
    strict_new = by_group["strict", "new"]["skip"]
    summary = {
        "status": status, "reason": reason, "scope": scope,
        "strict_old": {"signals": strict_old["signals"], "additional_active_lock": strict_old["orders"]},
        "strict_new": {"signals": strict_new["signals"], "additional_active_skip": strict_new["orders"]},
        "order_submission": "STOP", "execution": "UNKNOWN",
    }
    return summary, records, limits


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    args.output.mkdir()
    days = feed.previous.DAYS
    days = days[days.index("2010-07-30"):]
    closes = (*days[1:], "2021-12-31")
    summary, records, limits = study(feed.walk(args.data), zip(days, closes, strict=True))
    write_csv(args.output / "tickets.csv", records)
    write_csv(args.output / "cost_cap.csv", limits)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    demo = args.repo / "research/hq_reviews/r139/results/sol_4/examples"
    partial, refusal = (file_result(demo / name) for name in ("partial.json", "refusal.json"))
    (args.output / "section.md").write_text(
        section(summary, records, limits, partial, refusal), encoding="utf-8",
    )
    return 0 if summary["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
