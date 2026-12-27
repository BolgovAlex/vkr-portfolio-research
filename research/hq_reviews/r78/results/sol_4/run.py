"""Статические денежные границы для сохраненных исполнений трех стартов R70"""

import argparse
import csv
import json
import sys
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from envelope import envelope, solve_witness, witness_value
from evidence import BASE_SHA, BP, FEE, MARKET_KEY, MODELS, PAIRS, START_USD, YEARS, load_archive, require


ZERO = Fraction(0)


def pct_of_start(value):
    return value * 100 / START_USD


def direct_costs(keys, x, y, shifts):
    costs_x = costs_y = ZERO
    for row, shift in zip(keys, shifts, strict=True):
        if shift:
            costs_x += row["costs"][x] * shift
            costs_y += row["costs"][y] * shift
    return costs_x, costs_y


def costs_at_limit(keys, x, y, boundary, cap):
    return direct_costs(keys, x, y, solve_witness(keys, x, y, cap, boundary))


def overlap(keys, x, y, cap):
    shared = [row for row in keys if row["quantities"][x] and row["quantities"][y]]
    complete = sum(row["quantities"][x] == row["quantities"][y] for row in shared)
    cancelled = sum((min(row["costs"][x], row["costs"][y]) for row in shared), ZERO)
    answer = {"shared_keys": len(shared), "equal_quantity_keys": complete, "shared_cost_coefficient_usd": cancelled,
              "matched_cost_reduction_at_touch_usd": None, "largest_common_key_at_touch": None}
    if cap is not None and shared:
        pieces = [(min(row["costs"][x], row["costs"][y]) * min(cap, row["headroom"]), row) for row in shared]
        amount, row = max(pieces, key=lambda pair: pair[0])
        answer["matched_cost_reduction_at_touch_usd"] = sum((value for value, _ in pieces), ZERO)
        answer["largest_common_key_at_touch"] = {
            **{name: row[name] for name in MARKET_KEY}, "price_usd": row["price_usd"],
            "quantity_x": row["quantities"][x], "quantity_y": row["quantities"][y],
            "common_quantity": min(row["quantities"][x], row["quantities"][y]),
            "limiting_models": row["limiting_models"], "headroom_bp": row["headroom"] * BP,
            "cancelled_cost_usd": amount,
        }
    return answer


def certificate(keys, x, y, d0, cap, boundary, label, expected):
    shifts = solve_witness(keys, x, y, cap, boundary)
    value = witness_value(keys, x, y, d0, shifts, cap=cap)
    cx, cy = direct_costs(keys, x, y, shifts)
    require(value == d0 - cx + cy and (expected is None or value == expected),
            f"Не сходится достигающий набор {keys[0]['year']}/{x}-{y}/{label}")
    return {
        "year": keys[0]["year"], "pair": f"{x}-{y}", "case": label, "boundary": boundary, "cap_bp": cap * BP,
        "shifted_keys": sum(shift > 0 for shift in shifts),
        "binding_keys": sum(0 < shift == row["headroom"] for row, shift in zip(keys, shifts, strict=True)),
        "cost_x_usd": cx, "cost_y_usd": cy, "cost_x_pct_of_start": pct_of_start(cx),
        "cost_y_pct_of_start": pct_of_start(cy), "difference_usd": value,
    }, shifts


def case_witnesses(keys, x, y, d0, result):
    crossing = result["crossing"]
    all_shift = result["uniform"]
    cases = [
        (result["max_cap"], "lower", "lower_saturated", result["saturated_lower"]),
        (result["max_cap"], "upper", "upper_saturated", result["saturated_upper"]),
        (all_shift["max_cap"], "uniform", "uniform_endpoint", all_shift["at_max"]),
    ]
    if crossing["boundary"] is not None and crossing["first_cap"] is not None:
        boundary, root = crossing["boundary"], crossing["first_cap"]
        cases.append((root, boundary, "first_touch", ZERO))
        if crossing["strict_change"]:
            opposite = next(row for row in result["vertices"] if row["cap"] > root and row[boundary] * d0 < 0)
            probe = (root + opposite["cap"]) / 2
            cases.append((probe, boundary, "strict_opposite", None))
    sums, details = [], []
    for cap, boundary, label, expected in cases:
        check, shifts = certificate(keys, x, y, d0, cap, boundary, label, expected)
        if label == "strict_opposite":
            require(check["difference_usd"] * d0 < 0, f"Строгий знак не подтвержден {check['year']}/{x}-{y}")
        sums.append(check)
        for row, shift in zip(keys, shifts, strict=True):
            if shift and boundary != "uniform":
                details.append({**{name: row[name] for name in MARKET_KEY}, "pair": check["pair"], "case": label,
                                "shift_bp": shift * BP, "headroom_bp": row["headroom"] * BP,
                                "cost_x_usd": row["costs"][x] * shift, "cost_y_usd": row["costs"][y] * shift})
    return sums, details


def curve_data(keys, x, y, d0, result):
    boundary = result["crossing"]["boundary"] or "lower"
    points = []
    for row in result["vertices"]:
        cap = row["cap"]
        cx, cy = costs_at_limit(keys, x, y, boundary, cap)
        require(d0 - cx + cy == row[boundary], f"Не достигнута вершина {keys[0]['year']}/{x}-{y}/{cap}")
        points.append({"year": keys[0]["year"], "pair": f"{x}-{y}", "cap_bp": cap * BP,
                       "lower_usd": row["lower"], "upper_usd": row["upper"],
                       "lower_slope_right_usd_per_bp": row["lower_slope_right"] / BP,
                       "upper_slope_right_usd_per_bp": row["upper_slope_right"] / BP,
                       "costs_attain_boundary": boundary, "cost_x_usd": cx, "cost_y_usd": cy,
                       "cost_x_pct_of_start": pct_of_start(cx), "cost_y_pct_of_start": pct_of_start(cy)})
    return points


def pair_details(year, x, y, keys, result, certificates):
    touching = next((row for row in certificates if row["case"] == "first_touch"), None)
    strict = next((row for row in certificates if row["case"] == "strict_opposite"), None)
    uniform = result["uniform"]
    first = result["crossing"]["first_cap"]
    limiters = [{**{name: row[name] for name in MARKET_KEY}, "limiting_models": row["limiting_models"]}
                for row in keys if row["headroom"] == uniform["max_cap"]]
    return {
        "year": year, "pair": f"{x}-{y}", "initial_difference_usd": result["d0"],
        "chosen_boundary": result["crossing"]["boundary"], "boundary_status": result["crossing"]["status"],
        "first_loss_cap_bp": first * BP if first is not None else None,
        "strict_change": result["crossing"]["strict_change"],
        "saturation_cap_bp": result["max_cap"] * BP, "saturated_lower_usd": result["saturated_lower"],
        "saturated_upper_usd": result["saturated_upper"], "uniform_max_cap_bp": uniform["max_cap"] * BP,
        "uniform_at_max_usd": uniform["at_max"], "uniform_slope_usd_per_bp": uniform["slope"] / BP,
        "uniform_status": uniform["status"], "uniform_strict_change": uniform["strict_change"],
        "uniform_first_loss_cap_bp": uniform["first_cap"] * BP if uniform["first_cap"] is not None else None,
        "touch_cost_x_usd": touching["cost_x_usd"] if touching else None,
        "touch_cost_y_usd": touching["cost_y_usd"] if touching else None,
        "first_touch_shifted_keys": touching["shifted_keys"] if touching else None,
        "first_touch_binding_keys": touching["binding_keys"] if touching else None,
        "strict_witness_cap_bp": strict["cap_bp"] if strict else None,
        "strict_witness_difference_usd": strict["difference_usd"] if strict else None,
        "uniform_limiting_keys": limiters,
        **overlap(keys, x, y, first),
    }


def flat_key(row):
    result = {**{name: row[name] for name in MARKET_KEY}, "price_usd": row["price_usd"],
              "headroom_ratio": row["headroom"], "headroom_bp": row["headroom"] * BP,
              "limiting_models": row["limiting_models"]}
    for model in MODELS:
        result.update({f"quantity_{model}": row["quantities"][model], f"limit_{model}_usd": row["limits"][model],
                       f"cost_coefficient_{model}_usd": row["costs"][model]})
    for x, y in PAIRS:
        result.update({f"common_quantity_{x}_{y}": min(row["quantities"][x], row["quantities"][y]),
                       f"coefficient_{x}_minus_{y}_usd": row["costs"][y] - row["costs"][x]})
    return result


def analyze(repo):
    hashes, timeline, batches, keys, unknown = load_archive(repo)
    pair_years, curves, sums, details, panels, coverage = [], [], [], [], [], []
    for year in YEARS:
        selected = [row for row in keys if row["year"] == year]
        stats = timeline[year]
        coverage.append({"year": year, "start": stats["start"], "end": stats["end"], "sessions": stats["session_count"],
                         "batches": sum(book[0] == year for book in batches), "price_keys": len(selected),
                         "archived_fills": sum(bool(row["quantities"][model]) for row in selected for model in MODELS),
                         "unconfirmed_fills": sum(row["year"] == year for row in unknown)})
        for x, y in PAIRS:
            d0 = stats["terminal"][x] - stats["terminal"][y]
            result = envelope(selected, x, y, d0)
            path = curve_data(selected, x, y, d0, result)
            checks, witness_rows = case_witnesses(selected, x, y, d0, result)
            info = pair_details(year, x, y, selected, result, checks)
            curves.extend(path)
            sums.extend(checks)
            details.extend(witness_rows)
            pair_years.append(info)
            if info["pair"] == "B-M":
                points = [{**{name: row[name] for name in ("cap_bp", "lower_usd", "upper_usd")},
                           "cost_b_usd": row["cost_x_usd"], "cost_m_usd": row["cost_y_usd"]} for row in path]
                panels.append({"year": year, "points": points, "first_cap_bp": info["first_loss_cap_bp"],
                               "uniform_max_cap_bp": info["uniform_max_cap_bp"], "boundary": info["chosen_boundary"]})
    summary = {
        "base_sha": BASE_SHA, "inputs_sha256": hashes, "data_scope": "US_R70_ARCHIVE_THREE_SEPARATE_STARTS",
        "coverage": coverage, "start_usd_each": START_USD, "fee_bp": FEE * BP, "pairs": pair_years,
        "units": {"cap_bp": "basis points of archived own execution price", "usd": "USD without currency conversion",
                  "pct_of_start": "percent of the separate opening capital"},
        "real_execution": "UNKNOWN", "market_depth": "UNKNOWN", "observed_slippage": "UNKNOWN",
        "main_fee_10_bp_result": "UNKNOWN", "new_trading": "STOP",
    }
    thresholds = [{name: value for name, value in item.items() if not isinstance(value, (dict, list))}
                  for item in pair_years]
    return summary, {"market_keys.csv": [flat_key(row) for row in keys], "unknown_outcomes.csv": unknown,
                     "bounds.csv": curves, "thresholds.csv": thresholds, "witness_summary.csv": sums,
                     "witness_shifts.csv": details}, panels


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def encode_fraction(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неожиданный тип результата {type(value).__name__}")
    return str(value)


def generate(repo, target):
    from chart import price_chart
    from section import render

    summary, tables, panels = analyze(repo)
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(target / name, rows)
    serialized = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True, default=encode_fraction)
    (target / "summary.json").write_text(serialized + "\n", encoding="utf-8")
    (target / "price_sensitivity.svg").write_text(price_chart(panels), encoding="utf-8")
    (target / "section.md").write_text(render(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
