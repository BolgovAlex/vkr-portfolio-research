"""Один проход по фиксированным пакетам и открытые счетчики допуска"""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r140 import feed
from r140.results.sol_4.api import release
from r140.results.sol_4.app import file_result
from r140.results.sol_4.report import section

WINDOWS = ("strict", "late")
KINDS = ("STOP", "EMPTY", "SELL", "BUY", "MIXED")
PHASES = ("NOW", "PARTIAL", "FULL", "FIRST_SHARE_OPENS", "LAST_SHARE_BLOCKS")


class AuditError(ValueError):
    """Остановка с открытым кодом проверки"""


def mixed_phases(t):
    amounts = t["amounts"]
    full = release(t, amounts)
    if full["status"] != "RELEASE" or tuple(i for i, _ in full["buys"]) != t["buy"]:
        raise AuditError("FULL_CONFIRMATION_BREACH")
    now = release(t, (0,) * len(amounts))["status"] == "RELEASE"

    # Для каждой продажи оставляем одну акцию, подтверждая остальные
    one_left = [
        release(t, (*amounts[:i], n - 1, *amounts[i + 1:]))["status"] == "RELEASE"
        for i, n in enumerate(amounts)
    ]
    if now and not all(one_left):
        raise AuditError("NON_MONOTONE_RELEASE")

    # Отдельная проба с одним подтверждением от исходного состояния
    first_opens = not now and any(
        release(t, tuple(int(i == j) for j in range(len(amounts))))["status"] == "RELEASE"
        for i in range(len(amounts))
    )
    phase = "NOW" if now else ("PARTIAL" if any(one_left) else "FULL")
    flags = (phase,) + (("FIRST_SHARE_OPENS",) if first_opens else ()) + (
        ("LAST_SHARE_BLOCKS",) if not all(one_left) else ()
    )
    return len(full["buys"]), flags


def public_tables(packages, phases):
    """Оставить счетчики срезов и число строк на достаточной поддержке"""
    public_packages = [
        {k: v for k, v in row.items() if k not in ("buy_only_rows", "mixed_buy_rows")}
        | {"buy_rows_after_full": row["buy_only_rows"] + row["mixed_buy_rows"]}
        for row in packages
    ]
    public_phases = [
        row | {"buy_rows": row["buy_rows"] if (
            row["phase"] in ("NOW", "PARTIAL") and (row["dates"] == 0 or row["dates"] >= 5)
        ) else None}
        for row in phases
    ]
    return public_packages, public_phases


def window_counts(rows, transitions):
    by_kind = {w: Counter() for w in WINDOWS}
    by_phase = {w: {p: Counter() for p in PHASES} for w in WINDOWS}
    status, reason = "OK", None
    try:
        for expected, t in zip(transitions, rows, strict=True):
            s = t["state"]
            if (s["day"], s["end"]) != expected:
                raise AuditError("CALENDAR_MISMATCH")
            kind = t["kind"]
            if kind not in KINDS:
                raise AuditError("PACKAGE_KIND")
            w = "strict" if s["end"] <= feed.STRICT_END else "late"
            if kind == "MIXED":
                rows_at_release, flags = mixed_phases(t)
                by_kind[w]["mixed_buy_rows"] += rows_at_release
                for flag in flags:
                    by_phase[w][flag].update(dates=1, buy_rows=rows_at_release)
            elif kind == "BUY":
                by_kind[w]["buy_only_rows"] += len(t["buy"])
            by_kind[w][kind.lower()] += 1
            by_kind[w]["signals"] += 1
    except AuditError as exc:
        status, reason = "STOP", str(exc)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except (ValueError, KeyError):
        status, reason = "STOP", "INPUT_CONTRACT"

    package_fields = ("signals", *(k.lower() for k in KINDS), "buy_only_rows", "mixed_buy_rows")
    packages = [{"window": w, **{k: by_kind[w][k] for k in package_fields}} for w in WINDOWS]
    phases = [
        {"window": w, "phase": p, "dates": counts["dates"], "buy_rows": counts["buy_rows"]}
        for w in WINDOWS for p, counts in by_phase[w].items()
    ]
    packages, phases = public_tables(packages, phases)
    partial = next(r for r in phases if (r["window"], r["phase"]) == ("strict", "PARTIAL"))
    scope = {
        "signals": by_kind["strict"]["signals"] + by_kind["late"]["signals"],
        "strict_signals": by_kind["strict"]["signals"],
        "strict_mixed": by_kind["strict"]["mixed"], "late_mixed": by_kind["late"]["mixed"],
    }
    summary = {
        "status": status, "reason": reason, "scope": scope,
        "strict_partial": {k: partial[k] for k in ("dates", "buy_rows")},
        "order_submission": "STOP", "execution": "UNKNOWN",
    }
    return summary, packages, phases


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
    days = feed.previous.previous.DAYS
    days = days[days.index("2010-07-30"):]
    closes = (*days[1:], "2021-12-31")
    summary, packages, phases = window_counts(feed.walk(args.data), zip(days, closes, strict=True))
    write_csv(args.output / "packages.csv", packages)
    write_csv(args.output / "release.csv", phases)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    roles = args.repo / "research/hq_reviews"
    portfolio = roles / "r139/results/sol_4/examples/partial.json"
    examples = roles / "r140/results/sol_4/examples"
    wait, allowed = (file_result(portfolio, examples / name) for name in ("wait.json", "release.json"))
    (args.output / "section.md").write_text(
        section(summary, packages, phases, wait, allowed), encoding="utf-8",
    )
    return 0 if summary["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
