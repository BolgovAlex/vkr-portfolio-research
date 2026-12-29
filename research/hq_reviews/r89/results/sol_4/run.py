"""Воспроизводимый статический анализ Sol 4 из опубликованных проекций"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from data import BASE_SHA, KNOWN, MANIFEST, NO_HORIZON, UNKNOWN, Observation, load
from metrics import (
    GRID_BP, Day, aggregate_rows, coverage_and_moves, decimal, evaluate, exact,
    move_to, score_fields, sweep_rows,
)
from report import section
from sensitivity import COMMON, FEE, NO_COST, ONE_SIDE, Pair, Root, ZERO, model

FEE_BP = int(FEE * 10_000)
SCENARIOS = ((NO_COST, 0), *((mode, bp) for mode in (COMMON, ONE_SIDE) for bp in GRID_BP))
SCOPES = ("ALL", "2019", "2020", "2021", "ALL_EXCL_CHANGE", "2021_EXCL_CHANGE")


def _outcome_gap(obs: Observation) -> Fraction | None:
    a, b = obs.left.outcome, obs.right.outcome
    return a - b if a is not None and b is not None else None


def _bp(value: Fraction | None) -> str:
    return decimal(10_000 * value) if value is not None else ""


def _missing(obs: Observation) -> dict:
    entry, exit_, sessions = obs.left.period
    return {
        **obs.key.fields(), "status": obs.status,
        "reason": "NO_COMPLETE_PERIOD" if obs.status == NO_HORIZON else "R80_ASSET_UNKNOWN",
        "entry": entry, "exit": exit_, "sessions": sessions,
        "status_i": obs.left.status, "status_j": obs.right.status,
        "outcome_i_exact": exact(obs.left.outcome), "outcome_j_exact": exact(obs.right.outcome),
        "first_problem_i": obs.left.problem, "first_problem_j": obs.right.problem,
        "missing_interior_i": obs.left.missing_interior, "missing_interior_j": obs.right.missing_interior,
        "bad_events_i": obs.left.bad_events, "bad_events_j": obs.right.bad_events,
    }


def _threshold_row(obs, no_cost, fee, one: Root, common: Root) -> dict:
    pair = obs.comparison
    if pair is None:
        mark_gap = right_gap = None
    else:
        mark_gap = pair.i.mark - pair.j.mark
        right_gap = pair.i.right - pair.j.right
    return {
        **obs.key.fields(), "status": obs.status, "winner": obs.winner,
        "after_fee": fee.winner if fee is not None else "",
        "one_side_bp": _bp(one.shift), "common_bp": _bp(common.shift),
        "one_side_reason": one.reason, "common_reason": common.reason,
        "one_side_shift_exact": exact(one.shift), "common_shift_exact": exact(common.shift),
        "zero_cost_gap_exact": exact(no_cost.gap) if no_cost else "",
        "fee_gap_exact": exact(fee.gap) if fee else "",
        "fee_price_gap_exact": exact(mark_gap), "fee_right_gap_exact": exact(right_gap),
        "h_probability_exact": exact(obs.h), "b_probability_exact": exact(obs.b),
    }


def _root_row(obs: Observation, pair: Pair, mode: str, root: Root) -> dict:
    before, s, after = pair.witness(mode, root)
    gap0, gap_at, gap1 = pair.gap(mode, before) if before is not None else None, pair.gap(mode, s), pair.gap(mode, after)
    if gap_at != 0:
        raise AssertionError(f"Ненулевой разрыв на пороге {obs.key}")
    left = evaluate(obs, gap0) if gap0 is not None else None
    at, right = evaluate(obs, gap_at), evaluate(obs, gap1)
    return {
        **obs.key.fields(), "mode": mode, "reason": root.reason,
        "shift_bp": _bp(s), "shift_exact": exact(s),
        "left_bp": _bp(before), "right_bp": _bp(after),
        "left_shift_exact": exact(before), "right_shift_exact": exact(after),
        "left_gap_exact": exact(gap0), "at_gap_exact": exact(gap_at), "right_gap_exact": exact(gap1),
        "left_winner": left.winner if left else "", "at_winner": at.winner, "right_winner": right.winner,
        "left_delta_exact": exact(left.delta) if left else "", "at_delta_exact": exact(at.delta),
        "right_delta_exact": exact(right.delta),
        "entry": obs.left.period[0], "exit": obs.left.period[1],
        "entry_i_cents": exact(obs.left.asset.entry_cents if obs.left.asset else None),
        "exit_i_cents": exact(obs.left.asset.exit_cents if obs.left.asset else None),
        "rights_i_usd": exact(obs.left.asset.rights_usd if obs.left.asset else None),
        "entry_j_cents": exact(obs.right.asset.entry_cents if obs.right.asset else None),
        "exit_j_cents": exact(obs.right.asset.exit_cents if obs.right.asset else None),
        "rights_j_usd": exact(obs.right.asset.rights_usd if obs.right.asset else None),
        "h_probability_exact": exact(obs.h), "b_probability_exact": exact(obs.b),
    }


def _grid_row(obs, mode, bp, value, fee) -> dict:
    if value is not None and fee is not None:
        order_change = move_to(fee.winner, value.winner)
        model_change = move_to(model(fee.delta), model(value.delta))
    else:
        order_change = model_change = ""
    return {
        **obs.key.fields(), "status": obs.status,
        "mode": mode, "fee_bp_per_side": 0 if mode == NO_COST else FEE_BP, "shift_bp_per_side": bp,
        "winner": value.winner if value else "",
        "stressed_side": fee.winner if fee and mode == ONE_SIDE and fee.winner != "TIE" else "",
        "gap_bp_of_entry": _bp(value.gap) if value else "",
        "gap_exact": exact(value.gap) if value else "",
        "order_change_vs_fee": order_change, "model_change_vs_fee": model_change,
        **(score_fields(value.h, value.b) if value else score_fields(None, None)),
    }


def calculate(observations):
    days = defaultdict(Day)
    thresholds, grid, roots, unavailable = [], [], [], []
    for obs in observations:
        pair = obs.comparison
        gross_gap = _outcome_gap(obs)
        baseline = evaluate(obs, gross_gap) if gross_gap is not None else None
        fee = evaluate(obs, pair.gap_at_zero) if pair else None
        one = pair.threshold(ONE_SIDE) if pair else Root(None, obs.status)
        common = pair.threshold(COMMON) if pair else Root(None, obs.status)
        thresholds.append(_threshold_row(obs, baseline, fee, one, common))
        if pair is None:
            unavailable.append(_missing(obs))
        else:
            for mode, root in ((COMMON, common), (ONE_SIDE, one)):
                if root.shift is not None:
                    roots.append(_root_row(obs, pair, mode, root))

        for mode, bp in SCENARIOS:
            result = None
            if pair is not None:
                result = baseline if mode == NO_COST else fee if bp == 0 else evaluate(
                    obs, pair.gap(mode, Fraction(bp, 10_000)),
                )
            days[obs.key.day, mode, bp].count(obs, baseline, fee, result)
            grid.append(_grid_row(obs, mode, bp, result, fee))
    return thresholds, grid, roots, unavailable, days


def _effect(current: str, baseline: str) -> dict:
    if not current or not baseline:
        return {"delta_change_vs_fee": "", "model_winner_at_fee": ""}
    original = Fraction(baseline)
    return {"delta_change_vs_fee": decimal(Fraction(current) - original), "model_winner_at_fee": model(original)}


def daily_rows(days):
    for (day, mode, bp), values in sorted(days.items()):
        h, b = values.mean()
        baseline_h, baseline_b = days[day, COMMON, 0].mean()
        scores = score_fields(h, b)
        base = exact(baseline_b - baseline_h) if baseline_h is not None and baseline_b is not None else ""
        yield {
            "year": day[0], "signal": day[1], "mode": mode, "shift_bp": bp,
            **coverage_and_moves(values.statuses, values.changes), **scores,
            **_effect(scores["delta_exact"], base),
        }


def scores_rows(days):
    rows = list(aggregate_rows(days, SCENARIOS, SCOPES))
    base = {(row["scope"], row["weight"]): row["delta_exact"] for row in rows
            if row["mode"] == COMMON and row["shift_bp"] == 0}
    for row in rows:
        yield {**row, **_effect(row["delta_exact"], base[row["scope"], row["weight"]])}


def summary(root, observations, thresholds, roots, daily, scores, sweep):
    counts = Counter(obs.status for obs in observations)
    nearest = {mode: min((row for row in roots if row["mode"] == mode),
                         key=lambda row: Fraction(row["shift_exact"]), default=None)
               for mode in (COMMON, ONE_SIDE)}
    main = [row for row in scores if row["scope"] == "ALL" and row["weight"] == "DATE_EQUAL"]
    return {
        "base_sha": BASE_SHA,
        "input_manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "country": "US",
        "years": ["2019", "2020", "2021"],
        "fee_bp_per_side": FEE_BP,
        "active_dates": len({obs.key.day for obs in observations}),
        "full_horizon_dates": len({obs.key.day for obs in observations if obs.status != NO_HORIZON}),
        "statuses": {key: counts[key] for key in (KNOWN, UNKNOWN, NO_HORIZON)},
        "zero_cost_matches": sum(row["status"] == KNOWN and bool(row["winner"]) for row in thresholds),
        "fee_only_order_changes": sum(row["status"] == KNOWN and row["after_fee"] != row["winner"]
                                      for row in thresholds),
        "root_reason_counts": {
            field: dict(Counter(row[field] for row in thresholds))
            for field in ("one_side_reason", "common_reason")
        },
        "nearest_pair_roots": nearest,
        "main_brier_grid": main,
        "daily_strict_model_switches": {
            mode: {str(bp): sum(
                row["mode"] == mode and row["shift_bp"] == bp
                and row["model_winner"] in {"H", "B"} and row["model_winner_at_fee"] in {"H", "B"}
                and row["model_winner"] != row["model_winner_at_fee"]
                for row in daily
            ) for bp in GRID_BP} for mode in (COMMON, ONE_SIDE)
        },
        "date_equal_exact_sweep": sweep,
        "market_execution": "UNKNOWN",
        "order_admission": "STOP",
    }


def write_csv(out: Path, name: str, rows: list[dict]):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root: Path, out: Path):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    observations = load(root)
    thresholds, grid, roots, unavailable, days = calculate(observations)
    daily, scores, sweep = list(daily_rows(days)), list(scores_rows(days)), list(sweep_rows(observations, SCOPES))
    totals = summary(root, observations, thresholds, roots, daily, scores, sweep)

    out.mkdir()
    for name, rows in (
        ("thresholds", thresholds), ("grid", grid), ("roots", roots),
        ("unavailable", unavailable), ("daily", daily), ("scores", scores), ("sweep", sweep),
    ):
        write_csv(out, name + ".csv", rows)
    (out / "summary.json").write_text(
        json.dumps(totals, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    (out / "section.md").write_text(section(totals, scores, sweep), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError) as error:
        raise SystemExit(f"STOP: {error}") from error
