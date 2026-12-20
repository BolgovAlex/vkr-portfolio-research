"""N2. Compare saved targets and adjacent lot changes through submission"""

import argparse
from collections import Counter
import csv
from decimal import Context, Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from sensitivity import (allocation_verdict, binary_bracket, decimal_bracket, focal, order_differences,
                         packet, prices_at_signal, require, target_shares, ulp_steps)
from state import SOURCE_PATHS, load


CTX = Context(prec=40, rounding=ROUND_HALF_EVEN)
N1_SCALE = F(4, 10**13)
SERIES = dict(H="historical_standard", B="boosted_standard", M="markowitz_standard")


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_pinned(root, pins):
    for name, expected in pins.items():
        require(digest(root / name) == expected, f"SHA-256 mismatch: {name}")


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       default=str, allow_nan=False) + "\n").encode()


def table(rows):
    stream = io.StringIO(newline="")
    out = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return stream.getvalue().encode()


def hq_lots(base, hq):
    with localcontext(CTX):
        module = runpy.run_path(str(hq / "verify.py"))
        pins = module["PINS"]["inputs"]
        data = {key: module["checked"](base, pins[key]) for key in ("na20", "marks")}
        books = json.loads(data["na20"])["branches"]
        observed = module["lots"](data, {name: books[name] for name in SERIES.values()})
    require(observed == (hq / "lots.csv").read_bytes(), "HQ lots differ")
    return observed


def hq_keys(data):
    return {
        (row["series"], row["signal"], row["security_id"]): (
            D(row["held"]), F(row["price_usd"]), F(row["target_shares_minus_held"]), D(row["signed_order"])
        )
        for row in csv.DictReader(io.StringIO(data.decode()))
    }


def rational_cut(case, key, count):
    share_value = F(case["marks"][key]) / F(case["nav"])
    cut = count * share_value
    exact = [int(point / share_value) for point in (cut - share_value / 2, cut, cut + share_value / 2)]
    require(exact == [count - 1, count, count], "Rational threshold does not straddle one integer")
    return cut


def probe(case, key, count, direction, baseline, nominal_orders):
    cut = rational_cut(case, key, count)
    lo, hi = binary_bracket(case, key, cut, count)
    changed = D(str(lo if direction == "down" else hi))
    weights = case["targets"] | {key: changed}
    verdict = allocation_verdict(case, weights)
    if verdict["ledger"]:
        result = packet(case, weights, nominal_orders)
        changed_rows = order_differences(baseline.submitted, result.submitted)
    else:
        result, changed_rows = None, []
    return cut, lo, hi, changed, verdict, result, changed_rows


def first_submitted_change(case, key, count, direction, before, nearest, nominal_orders):
    """Continue through cash-masked adjacent cells using the same fixed state"""
    result = nearest
    initial = count
    step = -1 if direction == "down" else 1
    max_count = int(F(case["nav"]) / F(case["marks"][key])) + 1
    while result[4]["ledger"] and 0 < count <= max_count:
        if result[-1]:
            return count, abs(count - initial) + 1, result
        count += step
        if not 0 < count <= max_count:
            break
        result = probe(case, key, count, direction, before, nominal_orders)
    return None, None, None


def interval(case, key, current_lots, direction, baseline, nominal_orders):
    weights = case["targets"]
    nav, mark = case["nav"], case["marks"][key]
    target = weights[key]
    held = case["held"].get(key, D(0))
    shares_per_weight = F(nav) / F(mark)
    exact_target_shares = F(target) * shares_per_weight
    cell_lower = F(current_lots) / shares_per_weight
    cell_upper = F(current_lots + 1) / shares_per_weight
    count = current_lots if direction == "down" else current_lots + 1
    row = {
        "model": case["model"], "signal": case["day"], "security_id": key,
        "forecast_support": key in case["universe"], "held": held, "mark_price_usd": mark,
        "mark_source": "held_close" if held else "signal_reference", "saved_weight": target,
        "raw_target_shares_exact": exact_target_shares, "raw_target_lots": current_lots,
        "current_raw_interval": f"[{cell_lower},{cell_upper})", "direction": direction,
        "threshold_lots": count,
        "threshold_weight_exact": None, "distance_to_cut_shares_exact": None,
        "rational_lots_left_on_right": None, "cut_at_held_shares": None,
        "decimal_nearest_to_rational": None, "decimal_nearest_lots": None, "decimal_exact": None,
        "decimal_math_left": None, "decimal_math_left_lots": None,
        "decimal_cut_lower": None, "decimal_cut_upper": None,
        "binary64_lower_w": None, "binary64_upper_w": None, "binary64_str_exact": None,
        "adjacent_weight": None, "adjacent_weight_delta": None, "adjacent_ulp_steps": None,
        "ledger_accepts": None, "postfee_accepts": None, "allocation_status": "zero_lot_lower_boundary",
        "target_weight_sum_before": sum(weights.values()),
        "target_weight_sum_after": None, "binary64_postfee_name_min_slack": None,
        "binary64_postfee_risky_slack": None,
        "exact_postfee_name_min_slack": None, "exact_postfee_risky_slack": None,
        "raw_signed_before": focal(baseline.raw, key), "raw_signed_after": None,
        "submitted_signed_before": focal(baseline.submitted, key), "submitted_signed_after": None,
        "reserve_before_usd": baseline.reserved, "reserve_after_usd": None,
        "buy_scale_before": baseline.scale, "buy_scale_after": None, "changed_rows": None,
        "first_submitted_threshold_lots": None, "first_submitted_weight": None,
        "first_submitted_raw_steps": None, "first_submitted_allocation_accepts": None,
        "first_submitted_allocation_status": None, "first_submitted_changed_rows": None,
    }
    if count == 0:
        return row, None, None
    nearest = probe(case, key, count, direction, baseline, nominal_orders)
    cut, lo, hi, changed, verdict, result, changes = nearest
    distance = abs(exact_target_shares - count)
    row.update({
        "threshold_weight_exact": cut, "distance_to_cut_shares_exact": distance,
        "rational_lots_left_on_right": f"{count - 1}/{count}/{count}",
        "cut_at_held_shares": count == held,
        **decimal_bracket(case, key, cut, count),
        "binary64_lower_w": repr(lo), "binary64_upper_w": repr(hi),
        "binary64_str_exact": cut in (F(str(lo)), F(str(hi))),
        "adjacent_weight": changed, "adjacent_weight_delta": F(changed) - F(target),
        "adjacent_ulp_steps": ulp_steps(target, changed),
        "ledger_accepts": verdict["ledger"], "postfee_accepts": verdict["allocation"],
        "allocation_status": "ok" if verdict["allocation"] else verdict["allocation_reason"] or "ledger_rejected",
        "target_weight_sum_after": sum(weights.values()) - target + changed,
        "binary64_postfee_name_min_slack": verdict["binary64_postfee_name_min_slack"],
        "binary64_postfee_risky_slack": verdict["binary64_postfee_risky_slack"],
        "exact_postfee_name_min_slack": verdict["exact_postfee_name_min_slack"],
        "exact_postfee_risky_slack": verdict["exact_postfee_risky_slack"],
    })
    if result is None:
        return row, None, None
    require(result.raw != baseline.raw, "Adjacent lot boundary did not change the raw packet")
    row.update(raw_signed_after=focal(result.raw, key), submitted_signed_after=focal(result.submitted, key),
               reserve_after_usd=result.reserved, buy_scale_after=result.scale, changed_rows=len(changes))
    changed_at, steps, first = first_submitted_change(case, key, count, direction, baseline, nearest, nominal_orders)
    eligible, nearby = None, None
    if first is not None:
        first_cut, _, _, first_weight, first_verdict, first_result, first_changes = first
        row.update(first_submitted_threshold_lots=changed_at, first_submitted_weight=first_weight,
                   first_submitted_raw_steps=steps, first_submitted_allocation_accepts=first_verdict["allocation"],
                   first_submitted_allocation_status=first_verdict["allocation_reason"] or "ok",
                   first_submitted_changed_rows=len(first_changes))
        if first_verdict["allocation"]:
            candidate = {
                "model": case["model"], "signal": case["day"], "security_id": key, "direction": direction,
                "nav_usd": nav, "cash_usd": case["cash"], "held": held, "mark_usd": mark,
                "exact_cut": first_cut, "saved_weight": target, "new_weight": first_weight,
                "delta_weight": first_weight - target, "binary64_steps": ulp_steps(target, first_weight),
                "saved_distance_to_cut_shares": abs(exact_target_shares - changed_at),
                "raw_target_lots_before": current_lots,
                "raw_target_lots_after": target_shares(case, key, first_weight),
                "raw_signed_before": focal(baseline.raw, key), "raw_signed_after": focal(first_result.raw, key),
                "submitted_signed_before": focal(baseline.submitted, key),
                "submitted_signed_after": focal(first_result.submitted, key),
                "before_reserved_usd": baseline.reserved, "after_reserved_usd": first_result.reserved,
                "before_buy_scale": baseline.scale, "after_buy_scale": first_result.scale,
                "old_weight_verdict": allocation_verdict(case, weights), "new_weight_verdict": first_verdict,
                "original_submitted": baseline.submitted, "changed_submitted": first_result.submitted,
                "order_differences": first_changes,
            }
            eligible = candidate
            if candidate["saved_distance_to_cut_shares"] < N1_SCALE:
                nearby = candidate
    return row, eligible, nearby


def witness_order(record):
    return abs(record["delta_weight"]), record["security_id"], record["direction"]


def evaluate(cases, nominal_orders, hq_original):
    counters, observed_hq = {}, {}
    decisions, intervals = [], []
    first, first_scaled = {}, {}
    seen = set()
    for case in sorted(cases, key=lambda x: (list(SERIES).index(x["model"]), x["day"])):
        model, day = case["model"], case["day"]
        seen.add((model, day))
        weights = case["targets"]
        require(prices_at_signal(case) == case["marks"] and allocation_verdict(case, weights)["allocation"],
                f"{model} {day}: inconsistent source marks or target limits")
        require(all(w == D(str(float(w))) for w in weights.values()), "Saved weight differs from binary64 representation")
        orig = packet(case, weights, nominal_orders)
        used = sum((q * p * (1 + case["fee"]) for _, q, p in orig.submitted if q > 0), D(0))
        require(orig.submitted == case["submitted"] and used == case["reserved_buys"],
                f"{model} {day}: original ordered package or submitted purchase reserve differs")
        decision_rows, candidates, small = [], [], []
        near_held = 0
        for key in sorted(weights):
            current = target_shares(case, key, weights[key])
            exact = F(case["nav"]) * F(weights[key]) / F(case["marks"][key])
            require(current >= 0 and int(exact) == current, "Saved weight disagrees with exact lot cell")
            if key in case["held"]:
                held = case["held"][key]
                price = F(case["marks"][key])
                gap = exact - F(held)
                if abs(gap) < N1_SCALE:
                    near_held += 1
                    observed_hq[(SERIES[model], day, key)] = (held, price, gap, focal(orig.submitted, key))
            for direction in ("down", "up"):
                row, eligible, nearby = interval(case, key, current, direction, orig, nominal_orders)
                decision_rows.append(row)
                if eligible:
                    candidates.append(eligible)
                if nearby:
                    small.append(nearby)
        count = Counter({
            "decisions": 1, "targets": len(weights), "held": len(case["held"]),
            "unheld": len(weights) - len(case["held"]), "zero_weights": sum(not w for w in weights.values()),
            "held_outside_forecast": len(case["held"].keys() - set(case["universe"])),
            "near_held_hq": near_held, "initial_cash_binding": int(orig.scale < 1),
            "baseline_submitted_rows": len(orig.submitted),
            "adjacent_nonzero_cuts": sum(r["threshold_weight_exact"] is not None for r in decision_rows),
            "decimal_exact_cuts": sum(bool(r["decimal_exact"]) for r in decision_rows),
            "binary64_str_exact_cuts": sum(bool(r["binary64_str_exact"]) for r in decision_rows),
            "decimal_math_left_already_upper": sum(r["decimal_math_left_lots"] == r["threshold_lots"]
                                                  for r in decision_rows),
            "ledger_adjacent": sum(bool(r["ledger_accepts"]) for r in decision_rows),
            "ledger_adjacent_submitted_changes": sum(bool(r["changed_rows"]) for r in decision_rows),
            "ledger_adjacent_cash_masked": sum(r["changed_rows"] == 0 for r in decision_rows),
            "postfee_adjacent": sum(bool(r["postfee_accepts"]) for r in decision_rows),
            "postfee_adjacent_submitted_changes": sum(bool(r["postfee_accepts"] and r["changed_rows"])
                                                     for r in decision_rows),
            "postfee_after_masking": sum(r["changed_rows"] == 0 and bool(r["first_submitted_allocation_accepts"])
                                        for r in decision_rows),
        })
        counters.setdefault(model, Counter()).update(count)
        if candidates and model not in first:
            first[model] = min(candidates, key=witness_order)
        if small and model not in first_scaled:
            first_scaled[model] = min(small, key=witness_order)
        decisions.append({
            "model": model, "signal": day, "prefix_fill_count": case["prefix_fill_count"],
            "nav_usd": case["nav"], "cash_usd": case["cash"], "unsettled_usd": case["unsettled"],
            "receivables_usd": case["receivables"], "marked_equity_usd": case["marked_equity"],
            "buy_reserve_before_scaling_usd": orig.reserved, "submitted_buy_reserve_usd": used,
            "buy_scale": orig.scale, **count,
            "upstream_eligible_nearest_submission_directions": len(candidates),
            "n1_scale_directions": len(small),
        })
        intervals.extend(decision_rows)
    require(len(seen) == len(cases) == 36 and all(counters[m]["decisions"] == 12 for m in SERIES),
            "Wrong scope for the fixed 2020 decisions")
    require(observed_hq == hq_keys(hq_original) and len(observed_hq) == 67, "N2 independent count differs from HQ")
    require(first.keys() == first_scaled.keys() == SERIES.keys(), "Missing eligible witness")
    witnesses = {"first_submission_change": first, "first_at_n1_scale": first_scaled}
    return decisions, intervals, witnesses, counters


def controls(cases, witnesses, nominal_orders):
    out = {}
    for model, witness in witnesses["first_at_n1_scale"].items():
        case = next(c for c in cases if (c["model"], c["day"]) == (model, witness["signal"]))
        key, targets = witness["security_id"], case["targets"]
        baseline = packet(case, targets, nominal_orders)
        injected = case["marks"][key] * 2
        alternate = case | {"reference_marks": case["reference_marks"] | {key: injected}}
        alternate["marks"] = prices_at_signal(alternate)
        require(packet(alternate, targets, nominal_orders) == baseline, "Held mark priority failed")
        corrupt = case | {"holding_marks": case["holding_marks"] | {key: injected}}
        corrupt["marks"] = prices_at_signal(corrupt)
        require(packet(corrupt, targets, nominal_orders).submitted != case["submitted"],
                "Held mark corruption went undetected")
        spent = packet(case | {"cash": D(0)}, targets, nominal_orders)
        sales = tuple(row for row in baseline.submitted if row[1] < 0)
        require(baseline.reserved > 0 and any(row[1] > 0 for row in baseline.submitted) and
                spent.reserved == baseline.reserved and spent.scale == 0 and spent.submitted == sales,
                "Reserve exhaustion did not suppress purchases and preserve sales")
        out[model] = {
            "signal": case["day"], "changed_held_price_detected": True,
            "changed_signal_reference_ignored_for_held": True, "buy_orders_with_cash": len(baseline.submitted) - len(sales),
            "buy_orders_after_cash_exhaustion": 0, "sell_orders_preserved": len(sales),
        }
    return out


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--hq", type=Path, required=True, help="HQ catalog containing verify.py, inputs.json and lots.csv")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="Compare existing artifacts byte for byte")
    args = parser.parse_args()
    base, hq = args.base.resolve(), args.hq.resolve()
    manifest = json.loads((HERE / "inputs.json").read_bytes())
    require(set(SOURCE_PATHS) <= manifest["base_inputs"].keys(), "An input used by state is unpinned")
    read_pinned(base, manifest["base_inputs"])
    read_pinned(hq, manifest["hq_inputs"])
    sys.path.insert(0, str(base))
    from tools.s09.conditional_path_2020 import nominal_orders

    hq_original = hq_lots(base, hq)
    with localcontext(CTX):
        cases = load(base)
        decisions, intervals, witnesses, totals = evaluate(cases, nominal_orders, hq_original)
        mutations = controls(cases, witnesses, nominal_orders)
    artifacts = {
        "decisions.csv": table(decisions), "intervals.csv": table(intervals),
        "witnesses.json": encode(witnesses), "hq_lots.csv": hq_original,
    }
    artifacts["receipt.json"] = encode({
        "base": manifest["base"], "hq": manifest["hq"], "manifest_sha256": digest(HERE / "inputs.json"),
        "results_sha256": {name: hashlib.sha256(value).hexdigest() for name, value in artifacts.items()},
        "decisions": len(decisions), "direction_rows": len(intervals), "totals": totals, "controls": mutations,
        "calendar": manifest["calendar"], "stop": "fixed original decision state through submitted orders",
        "solver_calls": 0, "execution_calls": 0,
    })
    for name, data in artifacts.items():
        path = args.output / name
        if args.check:
            require(path.read_bytes() == data, f"Changed artifact: {name}")
        else:
            with path.open("xb") as file:
                file.write(data)
    for model in SERIES:
        hit = witnesses["first_at_n1_scale"][model]
        print(model, totals[model]["held"], totals[model]["near_held_hq"], hit["signal"], hit["security_id"],
              f'{hit["submitted_signed_before"]} -> {hit["submitted_signed_after"]}',
              f'{hit["binary64_steps"]} binary64 steps')
    print(f"OK: {len(decisions)} fixed decisions, {len(intervals)} direction rows, exact HQ reference")


if __name__ == "__main__":
    run()
