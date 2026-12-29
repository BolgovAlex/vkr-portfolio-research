"""Опубликованные оценки R86 -> точные области R87. Никаких запросов к измерению."""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs import BASE, MANIFEST, Stop, load
from study import analyze
from chapter import section


def fmt(x):
    """Девять десятичных знаков только на выходе. Середины точны уже при семи."""
    if x is None:
        return ""
    if not isinstance(x, Q):
        return str(x)
    n = round(x * 10**9)
    return f"{'-' if n < 0 else ''}{abs(n)//10**9}.{abs(n)%10**9:09d}"


def save(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k:fmt(x) for k, x in row.items()})


def summarize(tables, groups):
    regs, pairs = tables["regions"], tables["pairs"]
    sens, cells = tables["sensitivity"], tables["cells"]
    nearest = min(sens, key=lambda r: r["change_pct"])
    farthest = max(sens, key=lambda r: r["change_pct"])
    return dict(
        status="OK", stops=0, role="astra", base_sha=BASE, manifest_sha256=MANIFEST,
        domain="positive integer cents", benchmark="CANDIDATE", independent_close="UNKNOWN",
        external_extractions=0, trading_runs=0, methods_available=Counter(
            len(r["available"].split("|")) for r in sens),
        price_status=Counter(r["price_status"] for r in sens),
        intervals=len(regs), tails=sum(r["last_cent"] is None for r in regs),
        integer_midpoint_ties=sum(r["kind"] == "MIDPOINT" for r in regs),
        coincident_leader_regions=sum(r["kind"] == "LEVEL" and "|" in r["winners"] for r in regs),
        empty_midpoints=sum(r["kind"] == "MIDPOINT" and r["state"] == "EMPTY" for r in cells),
        empty_levels=sum(r["kind"] == "LEVEL" and r["state"] == "EMPTY" for r in cells),
        pair_ties=Counter(r["tie_state"] for r in pairs),
        common_four_winners=Counter(r["winners"] for r in sens if len(r["available"].split("|")) == 4),
        pair_count=len(pairs), no_tie_anywhere=sum(r["tie_cents"] is None for r in sens),
        first_change_tied=sum(r["tie_cents"] == r["change_cents"] for r in sens),
        strict_later_than_change=sum(r["strict_cents"] > r["change_cents"] for r in sens),
        unique_later_than_strict=sum(r["new_sole_cents"] > r["strict_cents"] for r in sens),
        nearest_pct=nearest, farthest_pct=farthest,
        comparison="MAE(PREV) - MAE(PEERS), bp relative to CANDIDATE",
        exclusions=len(tables["omissions"]), by_status=groups,
        row_counts={name: len(rows) for name, rows in tables.items()},
    )


def build(root, out):
    out.mkdir(exist_ok=False)
    try:
        cases = load(root)
        tables, groups = analyze(cases)
        summary = summarize(tables, groups)
        text = section(tables, summary)
        for name, rows in tables.items():
            save(out / (name + ".csv"), rows)
    except (Stop, FileNotFoundError) as exc:
        key, reason = ((exc.key, exc.reason) if isinstance(exc, Stop)
                       else (Path(exc.filename).name, "INPUT_ABSENT"))
        summary = dict(status="STOP", base_sha=BASE, key=key, reason=reason,
                       independent_close="UNKNOWN", external_extractions=0, trading_runs=0)
        text = "# STOP\n\nПроверка входов не пройдена. Основание и ключ сохранены в summary.json\n"
    (out / "section.md").write_text(text, encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, default=fmt, sort_keys=True,
        allow_nan=False, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary["status"]


if __name__ == "__main__":
    if len(sys.argv) != 3 or not Path(sys.argv[2]).is_absolute():
        raise SystemExit("run.py ROOT NEW_ABSOLUTE_DIRECTORY")
    status = build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(status)
    raise SystemExit(0 if status == "OK" else 2)
