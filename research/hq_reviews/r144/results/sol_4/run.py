"""Сводки выбора и результата при едином ценовом смещении"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r144 import feed
from r144.results.sol_4.api import GRID
from r144.results.sol_4.effects import CONTROLS, dispatch, scope_counts
from r144.results.sol_4.publication import Publication, delta
from r144.results.sol_4.report import section

CONTRASTS = (
    "bp", "price_percent", "control", "different_actions", "mean_log_bps", "support_months", "status", "sign",
)
DIAGNOSTICS = (
    "bp", "price_percent", "to_B", "to_H", "changed", "improved", "worsened", "equal",
)
PRICING = (
    "bp", "price_percent", "field", "arm", "side_flip_months", "mean_bps_capital", "support_months", "status",
)
REASONS = {
    "Сигнал": "CALENDAR_MISMATCH", "Закрытие": "CLOSE_MISMATCH",
    "Правая граница": "HISTORY_SCOPE", "Исход": "INVALID_OUTCOME",
    "Множитель": "INVALID_FACTOR", "Потолки": "REPRICE_STRUCTURE",
    "Исходный счет M": "M_BASELINE", "Состояние M": "M_STATE",
} | {
    r: r for r in (
        "REPRICE_STRUCTURE", "REPRICE_BALANCE", "BASELINE_CHECK", "BASE_CHOICE",
        "COST_SHIFT_IDENTITY", "CAPITAL_DOMAIN", "HISTORY_SCOPE", "STRUCTURAL_ZERO",
    )
}


def first_losses(contrasts):
    result = []
    for control in CONTROLS:
        points = [r for r in contrasts if r["control"] == control]
        status, bp = "POSITIVE_THROUGH_GRID", None
        if points[0]["sign"] is None:
            status = "UNKNOWN_SUPPORT"
        elif points[0]["sign"] <= 0:
            status = "NO_INITIAL_ADVANTAGE"
        else:
            for r in points[1:]:
                if r["sign"] is None:
                    status = "UNKNOWN_SUPPORT"
                    break
                if r["sign"] <= 0:
                    status, bp = "FIRST_NONPOSITIVE", r["bp"]
                    break
        result.append({"control": control, "status": status, "bp": bp})
    return result


def economic(by_bp):
    initial = by_bp[0]
    anchors = {c: tuple(t["contrasts"][c] for t in initial) for c in CONTROLS}
    # Числа другого раздела по двум направлениям исходного переключения
    switches = tuple(
        tuple(t["contrasts"]["by_H"] if t["fixed"] == arm else 0.0 for t in initial)
        for arm in ("H", "B")
    )
    existing = (*anchors.values(), *switches)
    public = Publication(a for a in existing if sum(abs(v) > feed.EPS for v in a) >= 5)
    result = []
    for bp, batch in by_bp.items():
        for control in CONTROLS:
            values = tuple(t["contrasts"][control] for t in batch)
            different = sum(t["active"][control] for t in batch)
            release = public.mean(values, centered=delta(values, anchors[control]), structural_zero=different == 0)
            release["mean_log_bps"] = release.pop("mean_bps")
            result.append({
                "bp": bp, "price_percent": bp / 100, "control": control, "different_actions": different,
                **release,
            })
    return result


def diagnostic(by_bp):
    result = []
    for bp, batch in by_bp.items():
        changed = [t for t in batch if t["fixed"] != t["diagnostic"]]
        result.append({
            "bp": bp, "price_percent": bp / 100, "to_B": sum(t["diagnostic"] == "B" for t in changed),
            "to_H": sum(t["diagnostic"] == "H" for t in changed), "changed": len(changed),
            "improved": sum(t["effect"] > 0 for t in changed), "worsened": sum(t["effect"] < 0 for t in changed),
            "equal": sum(t["effect"] == 0 for t in changed),
        })
    return result


def pricing(by_bp):
    initial = {k: tuple(t["cost"][k] for t in by_bp[0]) for k in ("commission", "slippage")}
    public = Publication((initial["commission"],))
    result = []
    for bp, batch in by_bp.items():
        for field in initial:
            values = tuple(t["cost"][field] for t in batch)
            release = public.mean(
                values, centered=delta(values, initial[field]), structural_zero=(bp == 0 and field == "slippage"),
            )
            result.append({
                "bp": bp, "price_percent": bp / 100, "field": field, "arm": "mix",
                "side_flip_months": None, "mean_bps_capital": release["mean_bps"],
                "support_months": release["support_months"], "status": release["status"],
            })
        for arm in feed.ARMS:
            result.append({
                "bp": bp, "price_percent": bp / 100, "field": "side_flip", "arm": arm,
                "side_flip_months": sum(arm in t["flips"] for t in batch), "mean_bps_capital": None,
                "support_months": None, "status": "COUNT",
            })
    return result


def analyze(rows):
    if len(rows) != len(feed.DAYS) - 1:
        raise ValueError("HISTORY_SCOPE")
    by_bp = {bp: [] for bp in GRID}
    for row in rows:
        for t in dispatch(row):
            by_bp[t["bp"]].append(t)
    return economic(by_bp), diagnostic(by_bp), pricing(by_bp)


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="Корень копии")
    parser.add_argument("output", type=Path, help="Новый каталог вне копии")
    parser.add_argument("data", type=Path, help="Разрешенные производные")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.repo.resolve()):
        parser.error("Выходной каталог должен находиться вне копии")
    args.output.mkdir()

    rows = []
    status, reason = "OK", None
    contrasts, diagnoses, costs = [], [], []
    try:
        rows.extend(feed.walk(args.data))
        contrasts, diagnoses, costs = analyze(rows)
    except OSError:
        status, reason = "STOP", "INPUT_UNAVAILABLE"
    except StopIteration:
        status, reason = "STOP", "INCOMPLETE_HISTORY"
    except (ValueError, KeyError, TypeError) as exc:
        status, reason = "STOP", REASONS.get(str(exc), "INPUT_CONTRACT")

    summary = {
        "status": status, "reason": reason, "scope": scope_counts(rows),
        "contrasts": contrasts, "diagnostic": diagnoses, "pricing": costs,
        "first_loss": first_losses(contrasts) if status == "OK" else [],
        "order_submission": "STOP", "execution": "UNKNOWN", "book_depth": "UNKNOWN",
    }
    for name, columns, records in (
        ("contrasts", CONTRASTS, contrasts), ("diagnostic", DIAGNOSTICS, diagnoses), ("pricing", PRICING, costs),
    ):
        write_csv(args.output / (name + ".csv"), columns, records)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
