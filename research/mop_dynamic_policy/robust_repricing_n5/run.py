"""N5: exact multiplier frontiers under frozen valuation and fill hypotheses"""

import argparse
from collections import Counter
import csv
from decimal import Context, Decimal as D, localcontext
from fractions import Fraction as F
import hashlib
import io
from itertools import product
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bounds import (FEE, HYPOTHESES, PRICE_MODES, STRESS_BPS, Box, ZERO, bracket, cell, classify,
                    interval, jumps, require)
from reference import load, verify


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       default=str, allow_nan=False) + "\n").encode()


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    out = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return stream.getvalue().encode()


def usd(value):
    value = F(value)
    with localcontext(Context(prec=50)):
        result = D(value.numerator) / D(value.denominator)
    require(F(result) == value, "Currency output would introduce rounding")
    return format(result, "f")


def verified_manifest(root):
    manifest = HERE / "manifest.json"
    data = manifest.read_bytes()
    frozen = json.loads(data)
    for name, expected in frozen["files_sha256"].items():
        with (root / name).open("rb") as file:
            require(hashlib.file_digest(file, "sha256").hexdigest() == expected,
                    f"SHA-256 mismatch before loading: {name}")
    return frozen, digest(data)


def axis(box):
    return {"model": box.state["model"], "signal": box.state["day"], "rule": box.state["rule"],
            "prices": box.mode, "rho_bp": box.rho_bp, "hypothesis": box.hypothesis}


def case_key(case):
    return case["model"], case["day"], case["rule"]


def failed_names(box, values):
    return [box.bounds[i].name for i in box.failures(values)]


def minima(box, point):
    name = min(range(4, 4 + box.n), key=point.slack.__getitem__)
    return {"cash_reserve_min_usd": usd(point.slack[0]), "cash_trade_min_usd": usd(point.slack[1]),
            "nav_min_usd": usd(point.slack[2]), "risky_slack_usd": usd(point.slack[3]),
            "name_slack_usd": usd(point.slack[name]), "tightest_name": box.bounds[name].name.removeprefix("name/"),
            "min_inventory_shares": min(point.slack[box.positions])}


def mask_summary(box, point):
    failed = box.failures(point.slack)
    worst_name = min(range(4, 4 + box.n), key=point.slack.__getitem__)
    worst_inventory = min(range(4 + box.n, 4 + 2 * box.n), key=point.slack.__getitem__)
    wanted = sorted({0, 1, 2, 3, worst_name, worst_inventory, *failed})
    return {
        "alpha": point.alpha,
        "signed_submission": {k: sign * q for k, sign, q in zip(box.ids, box.signs, point.sizes, strict=True) if q},
        "all_minimum_slacks": {b.name: x for b, x in zip(box.bounds, point.slack, strict=True)},
        "failed_constraints": failed_names(box, point.slack),
        "witnesses": [box.witness(point, i) for i in wanted],
    }


def result_row(box, out):
    last, first_bad = out.last, out.first_bad
    status = classify(box, out)
    refusal_allowed = not any(box.fixed)
    refusal_fails = bool(box.failures(box.start))
    reason = ""
    if status == "STOP":
        reason = "refusal_at_stressed_marks" if refusal_allowed and refusal_fails else "violating_execution_at_zero_buys"
    row = {
        **axis(box), "status": status, "stop_reason": reason, "refusal_allowed": int(refusal_allowed),
        "refusal_violates_at_stress": int(refusal_fails) if refusal_allowed else None,
        "original_buy_lines": sum(q > 0 for q in box.original),
        "original_buy_shares": sum(max(0, q) for q in box.original),
        "original_sale_lines": sum(q < 0 for q in box.original),
        "original_limit_reserve_usd": usd(sum(q * p for q, p in zip(box.base_sizes, box.reserve_cost, strict=True))),
        "zero_purchase_risky_slack_usd": usd(out.zero.slack[3]),
        "zero_purchase_name_slack_usd": usd(min(out.zero.slack[box.names])),
        "alpha_feasible": None, "last_package_alpha": None, "last_package_left": None,
        "alpha_supremum": None, "alpha_supremum_attained": None,
        "first_bad_alpha": first_bad.alpha if first_bad is not None else None,
        "first_bad_constraints": "|".join(failed_names(box, first_bad.slack)) if first_bad is not None else "",
        "buy_lines_reduced": None, "buy_lines_removed": None, "buy_shares_removed": None,
        "buy_shares_retained": None, "nominal_removed_usd": None, "limit_reserve_preserved_usd": None,
        "limit_reserve_released_usd": None, "cash_reserve_min_usd": None, "cash_trade_min_usd": None,
        "nav_min_usd": None, "risky_slack_usd": None, "name_slack_usd": None,
        "tightest_name": None, "min_inventory_shares": None,
    }
    proof = {
        "status": status, "zero_buys": mask_summary(box, out.zero),
        "last_package": mask_summary(box, last) if last is not None else None,
        "first_bad": mask_summary(box, first_bad) if first_bad is not None else None,
    }
    if status == "STOP" and refusal_allowed and refusal_fails:
        proof["refusal"] = [
            {"constraint": box.bounds[i].name, "slack": box.start[i], "signed_execution": {},
             "valuation_prices": {key: p * (1 + r) for key, p, r in
                                  zip(box.ids, box.mark, box.bounds[i].moves, strict=True)}}
            for i in box.failures(box.start)
        ]
        for item, i in zip(proof["refusal"], box.failures(box.start), strict=True):
            metrics, *_ = box.direct((0,) * box.n, box.bounds[i].moves)
            require(metrics[i] == item["slack"], "All-refusal witness differs from valuation")
    if last is not None:
        left, upper, closed = cell(box, last, first_bad)
        row.update(alpha_feasible=interval(ZERO, upper, closed), last_package_alpha=interval(left, upper, closed),
                   last_package_left=left, alpha_supremum=upper, alpha_supremum_attained=int(closed),
                   buy_shares_retained=sum(box.buy_sizes(last)))
        row.update({name: usd(value) if name.endswith("_usd") else value for name, value in box.removed(last).items()})
        row.update(minima(box, last))
    return row, proof


def key_upper(row):
    if row["alpha_supremum"] is None:
        return (F(-1), 0)
    return row["alpha_supremum"], row["alpha_supremum_attained"]


def compare_hypotheses(a, b, box_i, box_ii, result_i):
    require(key_upper(a) <= key_upper(b), "Confirmed sales worsened the universal guarantee")
    if key_upper(a) == key_upper(b):
        label = "same"
    elif a["status"] == "STOP":
        label = "rescued"
    else:
        label = "extended"
    test = result_i.last if result_i.last is not None else result_i.zero
    confirmed = box_ii.at(test.alpha)
    require(confirmed.sizes == test.sizes and all(x >= y for x, y in zip(confirmed.slack, test.slack, strict=True)),
            "Confirmed sales failed fill-set inclusion at the same multiplier")
    if not any(box_ii.fixed):
        require(confirmed == test and label == "same", "Hypotheses differ in a sale-free package")
    return {
        **{key: a[key] for key in ("model", "signal", "rule", "prices", "rho_bp")},
        "status_i": a["status"], "status_ii": b["status"], "alpha_i": a["alpha_feasible"],
        "alpha_ii": b["alpha_feasible"], "comparison": label, "comparison_alpha": test.alpha,
        "risky_margin_gain_same_alpha_usd": usd(confirmed.slack[3] - test.slack[3]),
        "minimum_name_gain_same_alpha_usd": usd(min(confirmed.slack[box_i.names]) - min(test.slack[box_i.names])),
        "nav_min_gain_same_alpha_usd": usd(confirmed.slack[2] - test.slack[2]),
    }


def check_n4(row, old):
    require(row["hypothesis"] == "I" and row["rho_bp"] == 0, "Invalid N4 comparison case")
    expected = "STOP" if old["n4_status"].startswith("STOP") else old["n4_status"]
    require(row["status"] == expected and (row["last_package_left"] is None or
            row["last_package_left"] == F(old["alpha"])), f"Zero revaluation differs from N4: {row}")


def artificial(nav, cash, rows):
    return {"model": "probe", "day": "synthetic", "rule": "synthetic", "nav": F(nav), "cash": F(cash),
            "rows": [{"key": k, "held": h, "mark": F(p), "sent": q, "limit": F(l) if q else None}
                     for k, h, p, q, l in rows]}


def controls():
    equality = Box(artificial("100.003", "100.003", [("A", 0, 5, 3, 5)]), "mark", 0, "I")
    ends = bracket(equality, jumps(equality.original))
    require(ends.last.alpha == F(2, 3) and ends.last.slack[4] == 0 and
            ends.first_bad.alpha == 1 and ends.first_bad.slack[4] < 0,
            "An exact equality at the jump must be accepted and the next endpoint excluded")

    drift = artificial(100, 90, [("A", 1, 10, 0, 10)])
    a = Box(drift, "mark", 0, "I")
    b = Box(drift, "mark", 10, "II")
    require(not a.failures(a.at(ZERO).slack) and b.at(ZERO).slack[4] == F("-0.009"),
            "Single-position drift must hit numerator and denominator")
    require(Box(drift, "mark", 10, "I").at(ZERO) == b.at(ZERO), "Sale-free hypotheses differ")

    zero_only = Box(artificial(100, 100, [("A", 0, 20, 1, 21)]), "mark", 0, "I")
    solution = bracket(zero_only, jumps(zero_only.original))
    require(classify(zero_only, solution) == "ZERO_ONLY" and solution.last.alpha == 0 and
            solution.first_bad.alpha == 1, "Zero admissible buys cannot be labeled STOP")

    reserve = Box(artificial(100, "5.10", [("A", 0, 5, 1, "5.25")]), "mark", 0, "II")
    point = reserve.at(F(1))
    require(point.slack[0] < 0 < point.slack[1], "Mark cash cannot substitute for limit reservation")
    require(set(failed_names(reserve, point.slack)) == {"cash_reserve"}, "Cash control failed the wrong limit")

    small = artificial(105, 80, [("A", 1, 8, 2, "8.40"), ("B", 2, 5, -2, "4.75"), ("C", 1, 7, 0, 7)])
    probes = 0
    for mode, hyp, rho_bp in product(PRICE_MODES, HYPOTHESES, (0, 10)):
        box = Box(small, mode, rho_bp, hyp)
        point = box.at(F(1))
        ranges = [range(n, n + 1) if locked else range(n + 1) for n, locked in zip(point.sizes, box.fixed, strict=True)]
        values = []
        for fills, relative in product(product(*ranges), product((-box.rho, box.rho), repeat=box.n)):
            signed = tuple(s * n for s, n in zip(box.signs, fills, strict=True))
            values.append(box.direct(signed, relative)[0])
        require(tuple(map(min, zip(*values, strict=True))) == point.slack,
                "Integer fills and valuation-corner brute force disagree")
        probes += len(values)
    return {"touching_jump": "pass", "open_supremum": "pass", "one_asset_drift": "pass",
            "no_sales_same_hypotheses": "pass", "zero_only_distinct_from_stop": "pass",
            "cash_reserved_at_limit": "pass", "exhaustive_small_integer_valuation_masks": probes}


def mask_control(boxes, official):
    base = F(official["B", "2020-02-28", "archive", "mark"]["alpha"])
    entries = {}
    marked = "CUSIP.931142103"
    sale = "CUSIP.233331107"
    base_rows = [boxes[bp, hypothesis] for bp, hypothesis in product((1, 10), HYPOTHESES)]
    for box in base_rows:
        point = box.at(base)
        i = next(i for i, b in enumerate(box.bounds) if b.name == f"name/{marked}")
        witness = box.witness(point, i)
        k = box.ids.index(sale)
        entries[f"{box.rho_bp}/{box.hypothesis}"] = {
            "sale_effect_at_frozen_submission": box.bounds[i].change[k] * point.sizes[k],
            "sold_units_in_mask": witness["signed_execution"].get(sale, 0),
            "witness": witness,
        }
    require(entries["1/I"]["sold_units_in_mask"] == -29 and entries["10/I"]["sold_units_in_mask"] == 0 and
            entries["1/II"]["sold_units_in_mask"] == entries["10/II"]["sold_units_in_mask"] == -29,
            "Expected one fixed-packet mask switch on B 28 February")
    require(entries["1/I"]["sale_effect_at_frozen_submission"] == F("-0.0647686") and
            entries["10/I"]["sale_effect_at_frozen_submission"] == F("0.2266901"),
            "Unexpected sale coefficient on the two sides of the switch")
    return {"signal": "2020-02-28", "model": "B", "prices": "mark", "fixed_alpha": base,
            "risky_name": marked, "sale_id": sale, "entries": entries,
            "switch_bp": FEE * 10_000, "reason": "Other-asset sale cost and avoided declining mark offset at rho = fee"}


def evaluate(packages, reference):
    kinds = Counter((c["model"], c["rule"]) for c in packages)
    require(kinds == {("H", "archive"): 12, ("B", "archive"): 12, ("M", "archive"): 12, ("M", "hold"): 12},
            "Unexpected source package budget")
    official = {(r["model"], r["signal"], r["rule"], r["prices"]): r for r in reference}
    require(len(official) == 96, "Incomplete published reference")
    results, compares, search = [], [], []
    masks, counts, effects = {}, Counter(), Counter()
    actual_switch = None
    for case in packages:
        points = jumps(tuple(r["sent"] for r in case["rows"]))
        for mode in PRICE_MODES:
            previous = {}
            boxes = {}
            for rho_bp in STRESS_BPS:
                summary, solutions = {}, {}
                for hyp in HYPOTHESES:
                    box = Box(case, mode, rho_bp, hyp)
                    boxes[rho_bp, hyp] = box
                    out = bracket(box, points)
                    row, proof = result_row(box, out)
                    if hyp in previous:
                        require(key_upper(row) <= key_upper(previous[hyp]), "Larger valuation box added admissible multipliers")
                    previous[hyp] = row
                    summary[hyp], solutions[hyp] = row, out
                    results.append(row)
                    name = "/".join(map(str, (*case_key(case), mode, rho_bp, hyp)))
                    masks[name] = proof
                    counts[(mode, rho_bp, hyp, row["status"])] += 1
                    for idx, step in enumerate(out.tested):
                        failed = failed_names(box, step.slack)
                        search.append({**axis(box), "test_no": idx + 1, "alpha": step.alpha, "allowed": int(not failed),
                                       "failed_constraints": "|".join(failed), **minima(box, step)})
                    if hyp == "I" and rho_bp == 0:
                        check_n4(row, official[(*case_key(case), mode)])
                compare = compare_hypotheses(summary["I"], summary["II"], boxes[rho_bp, "I"], boxes[rho_bp, "II"], solutions["I"])
                compares.append(compare)
                effects[(rho_bp, compare["comparison"])] += 1
            if case_key(case) == ("B", "2020-02-28", "archive") and mode == "mark":
                actual_switch = mask_control(boxes, official)
    require(len(results) == len(masks) == 768 and len(compares) == 384 and actual_switch is not None,
            "Unexpected search budget or missing B mask control")
    return {
        "frontiers.csv": csv_bytes(results), "comparison.csv": csv_bytes(compares),
        "search.csv": csv_bytes(search), "witnesses.json": encode(masks), "mask_switch.json": encode(actual_switch),
        "reference_joint.csv": csv_bytes(reference),
    }, {
        "packets": len(packages), "combinations": len(results), "comparisons": len(compares), "checked_points": len(search),
        "counts": {"/".join(map(str, k)): v for k, v in sorted(counts.items())},
        "comparison_counts": {"/".join(map(str, k)): v for k, v in sorted(effects.items())},
    }


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    require(__debug__, "Run with checks enabled")
    root = args.root.resolve()
    frozen, manifest_hash = verified_manifest(root)
    cases = load(root)
    rows, reference = verify(root, cases)
    print("Independently checked 96 N4 frontiers and the R18 joint radii", flush=True)
    synthetic = controls()
    artifacts, summary = evaluate(cases, rows)
    stats = {
        "base": frozen["base"], "start": frozen["start"], "manifest_sha256": manifest_hash,
        **summary, "reference": reference, "synthetic_controls": synthetic,
        "engine_calls": 0, "optimizer_calls": 0,
        "output_sha256": {name: digest(raw) for name, raw in artifacts.items()},
    }
    artifacts["receipt.json"] = encode(stats)
    for name, data in artifacts.items():
        path = args.out / name
        if args.check:
            require(path.read_bytes() == data, f"Changed artifact: {name}")
        else:
            with path.open("xb") as file:
                file.write(data)
    print(f'{summary["packets"]} packages / {summary["combinations"]} N5 cases / {summary["comparisons"]} paired hypotheses')
    for key, value in summary["comparison_counts"].items():
        print(key, value)
    print("Optimizer calls 0; trading engine calls 0")


if __name__ == "__main__":
    run()
