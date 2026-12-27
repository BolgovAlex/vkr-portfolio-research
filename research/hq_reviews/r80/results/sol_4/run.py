"""Условная проверка защитных лимитов на первом закрытии после сигнала R80"""

import argparse
import csv
import json
import sys
from fractions import Fraction
from pathlib import Path
from statistics import median


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from limits import SHIFTS_BP, side_case
from panel import BASE_SHA, YEARS, load_tape, require
from sensitivity import bounds_for_group


SIDES = ("buy", "sell")
COHORTS = ("active", "former", "all")
BP = 10_000
KEY = ("year", "signal", "date", "security_id")


def fraction_json(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неожиданный тип результата {type(value).__name__}")
    return str(value)


def paired_rows(tape):
    first, sensitivity = [], []
    for row in tape:
        cases = {side: side_case(row["mark_cents"], row["close_cents"], side) for side in SIDES}
        known = row["mark_cents"] is not None and row["close_cents"] is not None
        closure = {**row, "price_pair_status": "CONDITIONAL" if known else "UNKNOWN",
                   "move_bp_of_signal_mark": cases["buy"]["signal_move_bp"], "market_execution_status": "UNKNOWN"}
        for side, case in cases.items():
            closure.update({f"{side}_limit_cents": case["limit_cents"], f"{side}_base_status": case["base_status"],
                            f"{side}_headroom_bp_of_close": case["headroom_bp"]})
            touch, neighbor = case["touch"], case["next_adverse_tick"]
            detail = {**{field: row[field] for field in KEY}, "cohort": row["cohort"], "side": side,
                      "mark_cents": row["mark_cents"], "close_cents": row["close_cents"], "limit_cents": case["limit_cents"],
                      "base_status": case["base_status"], "signed_headroom_bp": case["headroom_bp"],
                      "one_cent_bp": case["quote_step_bp"], "first_grid_refusal_bp": case["first_grid_refusal_bp"],
                      "touch_bp": case["touch_bp"], "touch_cents": touch["price_cents"] if touch else None,
                      "touch_status": touch["status"] if touch else None,
                      "first_integer_refusal_bp": case["first_integer_refusal_bp"],
                      "next_adverse_tick_bp": case["next_adverse_tick_bp"],
                      "next_adverse_tick_cents": neighbor["raw_rounded_cents"] if neighbor else None,
                      "next_adverse_tick_status": neighbor["status"] if neighbor else None,
                      "next_adverse_tick_reason": neighbor["reason"] if neighbor else None}
            if touch and neighbor:
                require(touch["status"] == "PASS" and neighbor["status"] == "NEW_REFUSAL" and
                        touch["price_cents"] == case["limit_cents"], f"Порог не сверился {tuple(row[field] for field in KEY)}/{side}")
            for shift, sym in case["grid"].items():
                detail.update({f"price_at_{shift}_bp_cents": sym["price_cents"], f"rounded_at_{shift}_bp_cents": sym["raw_rounded_cents"],
                               f"status_at_{shift}_bp": sym["status"], f"reason_at_{shift}_bp": sym["reason"]})
            sensitivity.append(detail)
        first.append(closure)
    return first, sensitivity


def impact(first, sensitivities):
    coverage, moves = [], []
    for year in YEARS:
        by_year = [row for row in first if row["year"] == year]
        side_year = [row for row in sensitivities if row["year"] == year]
        for cohort in COHORTS:
            select = [row for row in by_year if row["cohort"] == cohort or cohort == "all"]
            move = [row["move_bp_of_signal_mark"] for row in select if row["move_bp_of_signal_mark"] is not None]
            moves.append({"year": year, "cohort": cohort, "total": len(select), "known": len(move),
                          "unknown": len(select) - len(move), "move_min_bp": min(move, default=None),
                          "move_max_bp": max(move, default=None), "move_median_bp": median(move) if move else None})
            for side in SIDES:
                observed = [row for row in side_year if row["side"] == side and (row["cohort"] == cohort or cohort == "all")]
                for shift in SHIFTS_BP:
                    stats = bounds_for_group(select, side, shift)
                    counts = (stats["initial_pass_known"], stats["initial_refusal_known"], stats["new_refusal_known"])
                    actual = (sum(row["base_status"] == "PASS" for row in observed),
                              sum(row["base_status"] == "INITIAL_REFUSAL" for row in observed),
                              sum(row[f"status_at_{shift}_bp"] == "NEW_REFUSAL" for row in observed))
                    require(counts == actual and stats["total"] == len(observed), f"Не совпали счетчики {year}/{cohort}/{side}/{shift}")
                    coverage.append({"year": year, "cohort": cohort, "side": side, "shift_bp": shift, **stats})
    return coverage, moves


def extrema(sensitivity):
    result = []
    for cohort in ("active", "all"):
        for side in SIDES:
            passing = [row for row in sensitivity if row["side"] == side and row["base_status"] == "PASS" and
                       (row["cohort"] == cohort or cohort == "all")]
            if not passing:
                continue
            cases = (
                ("cheapest_close", lambda row: row["close_cents"]),
                ("most_expensive_close", lambda row: -row["close_cents"]),
                ("first_touch", lambda row: row["touch_bp"]),
            )
            for label, measure in cases:
                row = min(passing, key=lambda row: (measure(row), row["date"], row["security_id"], row["year"], row["signal"]))
                after_one = row["price_at_1_bp_cents"]
                adverse_ticks = (after_one - row["close_cents"]) * (1 if side == "buy" else -1) if after_one is not None else None
                effective = adverse_ticks * row["one_cent_bp"] if adverse_ticks is not None else None
                result.append({"scope": cohort, "case": label, **row, "actual_adverse_ticks_at_1_bp": adverse_ticks,
                               "effective_adverse_bp_at_1_bp": effective})
    return result


def analyze(repo):
    sources, tape, input_counts = load_tape(repo)
    first, sensitivities = paired_rows(tape)
    coverage, moves = impact(first, sensitivities)
    extreme = extrema(sensitivities)
    summaries = [{name: row[name] for name in ("scope", "case", *KEY, "side", "cohort", "mark_cents", "close_cents", "limit_cents",
                  "signed_headroom_bp", "one_cent_bp", "touch_bp", "touch_cents", "touch_status", "next_adverse_tick_bp",
                  "next_adverse_tick_cents", "next_adverse_tick_status", "first_integer_refusal_bp", "first_grid_refusal_bp",
                  "actual_adverse_ticks_at_1_bp", "effective_adverse_bp_at_1_bp")} for row in extreme]
    summary = {"base_sha": BASE_SHA, "inputs_sha256": sources, "data_scope": "US_R80_STATIC_CONDITIONAL_TAPE",
               "input_counts": input_counts, "shifts_bp_of_close": list(SHIFTS_BP),
               "active_signal_keys": sum(row["cohort"] == "active" for row in first),
               "former_signal_keys": sum(row["cohort"] == "former" for row in first),
               "unknown_price_pairs": sum(row["price_pair_status"] == "UNKNOWN" for row in first),
               "event_rows_stop_on_first_sessions": sum(bool(row["event_stop_kinds"]) for row in first),
               "movements": moves, "coverage": coverage, "extrema": summaries, "market_execution": "UNKNOWN",
               "observed_slippage": "UNKNOWN", "spread": "UNKNOWN", "auction_volume": "UNKNOWN", "depth": "UNKNOWN",
               "new_trading": "STOP"}
    tables = {"coverage.csv": coverage, "signal_move.csv": moves, "extrema.csv": extreme}
    for year in YEARS:
        tables[f"first_session_{year}.csv"] = [row for row in first if row["year"] == year]
        tables[f"sensitivity_{year}.csv"] = [row for row in sensitivities if row["year"] == year]
    return summary, tables


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_summary(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True, default=fraction_json)
    path.write_text(text + "\n", encoding="utf-8")


def generate(repo, target):
    from section import render

    try:
        summary, tables = analyze(repo)
    except (ValueError, KeyError) as error:
        target.mkdir(parents=True, exist_ok=True)
        write_summary(target / "summary.json", {"base_sha": BASE_SHA, "input_status": "STOP",
                      "dependent_limit_checks": "UNKNOWN", "reason": str(error)})
        raise
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(target / name, rows)
    write_summary(target / "summary.json", summary)
    (target / "section.md").write_text(render(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
