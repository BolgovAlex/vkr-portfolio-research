"""N4: exact admissible common buy multipliers on the fixed 48 packages"""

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

from bounds import (Box, CRITERIA, FEE, NAME, RISKY, Step, ZERO, positions_at, require)
from inputs import load, verify_hashes


PRICE_MODES = ("mark", "limit")


def read(path):
    return json.loads(path.read_bytes())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       default=str, allow_nan=False) + "\n").encode()


def usd(value):
    f = F(value)
    with localcontext(Context(prec=50)):
        d = D(f.numerator) / D(f.denominator)
    require(F(d) == f, "USD output would be rounded")
    return format(d, "f")


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def prefix(case):
    return {"model": case["model"], "signal": case["day"], "rule": case["rule"]}


def audit_baseline(case, boxes):
    ids = boxes["mark"].ids
    original = boxes["mark"].original
    raw = tuple(r["raw"] for r in case["rows"])
    initial = positions_at(case, [0] * len(raw), "mark")
    direct = {"start": initial, "target": positions_at(case, raw, "mark")}
    for mode, box in boxes.items():
        bound = box.evaluate_sizes(box.base_sizes)
        direct["full_" + mode] = positions_at(case, original, mode)
        direct["box_" + mode] = bound[2], bound[box.name_slice]
        step = Step(F(1), box.base_sizes, bound)
        for idx in range(3 + box.n):
            box.witness(step, idx, "strict")
        require(bound[0] >= 0 and bound[1] > 0 and min(bound[box.short_slice]) >= 0,
                "The source package does not preserve cash, NAV or inventory")
        if mode == "limit":
            require(case["sent_reserve"] == case["cash"] - bound[0], "Source reserve differs")
    rows = []
    for label, (risky, names) in direct.items():
        tightest = names.index(min(names))
        row = {
            **prefix(case), "scenario": label, "nav_usd": usd(case["nav"]), "cash_usd": usd(case["cash"]),
            "raw_reserve_usd": usd(case["raw_reserve"]), "sent_reserve_usd": usd(case["sent_reserve"]),
            "changed_vs_archive": case["changed_vs_archive"],
            "risky_slack_usd": usd(risky), "name_slack_usd": usd(names[tightest]),
            "tightest": ids[tightest], "violating_names": sum(x < 0 for x in names),
            "new_name_violations": sum(x < 0 <= y for x, y in zip(names, initial[1], strict=True)),
            "new_total_violation": int(risky < 0 <= initial[0]),
        }
        expected = case["baseline"][label]
        require(all(str(value) == expected[k] if k in ("model", "signal", "rule", "scenario", "tightest")
                    else F(value) == F(expected[k]) for k, value in row.items()),
                f"Baseline differs from HQ: {prefix(case)} {label}")
        rows.append(row)
    return rows


def failure_names(box, step, criterion):
    return [box.bounds[i].name for i in box.failures(step.slack, criterion)]


def mask_summary(box, step, criterion):
    failures = box.failures(step.slack, criterion)
    lowest_name = box.worst_name(step.slack, criterion)
    lowest_short = min(range(3 + box.n, 3 + 2 * box.n), key=step.slack.__getitem__)
    indices = sorted({0, 1, 2, lowest_name, lowest_short, *failures})
    return {
        "alpha": step.alpha,
        "signed_submission": {k: s * q for k, s, q in zip(box.ids, box.signs, step.sizes, strict=True) if q},
        "all_minimum_slacks": {b.name: x for b, x in zip(box.bounds, step.slack, strict=True)},
        "failed_constraints": [box.bounds[i].name for i in failures],
        "witnesses": [box.witness(step, i, criterion) for i in indices],
    }


def jump_row(box, step, accepted):
    return {
        **prefix(box.state), "prices": box.mode, "alpha": step.alpha,
        "added_buy_lines": step.changed_buy_lines, "total_buy_shares": sum(box.buy_sizes(step)),
        "cash_min_usd": usd(step.slack[0]), "nav_min_usd": usd(step.slack[1]),
        "risky_slack_usd": usd(step.slack[2]), "name_slack_usd": usd(min(step.slack[box.name_slice])),
        "minimum_inventory_shares": min(step.slack[box.short_slice]),
        "weak_risky_margin_usd": usd(step.slack[2] - box.bounds[2].threshold("no_deeper")),
        "weak_name_margin_usd": usd(min(step.slack[i] - box.bounds[i].threshold("no_deeper")
                                       for i in range(3, 3 + box.n))),
        "strict_ok": int(accepted["strict"]), "weak_ok": int(accepted["no_deeper"]),
    }


def scan(box):
    jumps, last, first_bad = [], dict.fromkeys(CRITERIA), dict.fromkeys(CRITERIA)
    first, prev = None, None
    for step in box.steps():
        expected = tuple((q * step.alpha.numerator) // step.alpha.denominator if q > 0 else -q
                         for q in box.original)
        require(step.sizes == expected, "Simultaneous jump differs from exact floor")
        if prev is None:
            first = step
        else:
            require(step.alpha > prev.alpha and
                    all(x <= y for x, y in zip(step.slack, prev.slack, strict=True)),
                    "Nested fill boxes gave a looser worst-case bound")
        accepted = {criterion: not box.failures(step.slack, criterion) for criterion in CRITERIA}
        for criterion, ok in accepted.items():
            if ok:
                require(first_bad[criterion] is None, "A rejected prefix became admissible")
                last[criterion] = step
            elif first_bad[criterion] is None:
                first_bad[criterion] = step
        jumps.append(jump_row(box, step, accepted))
        prev = step
    require(first.alpha == 0 and prev.alpha == 1 and prev.sizes == box.base_sizes and
            prev.slack == box.evaluate_sizes(box.base_sizes), "Missing endpoint or incorrect incremental sweep")
    return jumps, first, last, first_bad


def interval_string(a, b, inclusive):
    return f"[{a},{b}]" if inclusive else f"[{a},{b})"


def summarize(box, first, last, bad, criterion):
    no_fills = Step(ZERO, (0,) * box.n, box.opening)
    starts_bad = bool(box.failures(no_fills.slack, criterion))
    if last is None:
        status = "STOP_PREEXISTING" if starts_bad else "STOP_SALES_ONLY"
        require(bad == first and bad.alpha == 0, "Infeasible case is missing its zero-buy witness")
    else:
        status = "FULL" if bad is None else "REDUCED"
    row = {
        **prefix(box.state), "prices": box.mode, "criterion": criterion, "status": status,
        "joint_start_ok": int(not box.failures(no_fills.slack, "strict")),
        "opening_risky_slack_usd": usd(box.opening[2]),
        "opening_name_slack_usd": usd(min(box.opening[box.name_slice])),
        "sales_only_risky_slack_usd": usd(first.slack[2]),
        "sales_only_name_slack_usd": usd(min(first.slack[box.name_slice])),
        "alpha_feasible": None, "alpha_supremum": None, "alpha_supremum_attained": None,
        "last_package_alpha": None, "last_package_left": None,
        "first_bad_alpha": bad.alpha if bad else None,
        "first_bad_constraints": "|".join(failure_names(box, bad, criterion)) if bad else "",
        "buy_lines_reduced": None, "buy_lines_removed": None, "buy_shares_removed": None,
        "nominal_removed_usd": None, "released_at_execution_prices_usd": None,
        "released_limit_reserve_usd": None, "cash_min_usd": None, "nav_min_usd": None,
        "risky_slack_usd": None, "name_slack_usd": None, "tightest_name": None,
        "min_inventory_shares": None,
    }
    receipt = {"status": status, "opening_no_fills": mask_summary(box, no_fills, criterion),
               "original_sales_and_zero_buys": mask_summary(box, first, criterion),
               "last_package": None, "first_bad": mask_summary(box, bad, criterion) if bad else None}
    if last is not None:
        upper = bad.alpha if bad else F(1)
        left = max((F(q, original) for q, original in zip(last.sizes, box.original, strict=True)
                    if original > 0), default=ZERO)
        require(left <= last.alpha and last.alpha <= upper and (bad is None or last.alpha < upper),
                "Incorrect right-open interval for the last admissible packet")
        reductions = box.removed(last)
        name_idx = box.worst_name(last.slack, "strict")
        row.update({
            "alpha_feasible": interval_string(ZERO, upper, bad is None),
            "alpha_supremum": upper, "alpha_supremum_attained": int(bad is None),
            "last_package_alpha": interval_string(left, upper, bad is None), "last_package_left": left,
            **{k: v for k, v in reductions.items() if k.startswith("buy_")},
            **{k + "_usd": usd(v) for k, v in reductions.items() if not k.startswith("buy_")},
            "cash_min_usd": usd(last.slack[0]), "nav_min_usd": usd(last.slack[1]),
            "risky_slack_usd": usd(last.slack[2]), "name_slack_usd": usd(last.slack[name_idx]),
            "tightest_name": box.bounds[name_idx].name.removeprefix("name/"),
            "min_inventory_shares": min(last.slack[box.short_slice]),
        })
        receipt["last_package"] = mask_summary(box, last, criterion)
    return row, receipt


def artificial(capital, cash, rows):
    return {"model": "probe", "day": "synthetic", "rule": "synthetic", "nav": F(capital), "cash": F(cash),
            "rows": [{"key": k, "held": h, "mark": F(p), "raw": q, "sent": q, "limit": F(a) if q else None}
                     for k, h, p, q, a in rows]}


def controls():
    equality = Box(artificial("100.003", "100.003", [("A", 0, 5, 3, 5)]), "mark")
    _, first, last, bad = scan(equality)
    row, _ = summarize(equality, first, last["strict"], bad["strict"], "strict")
    require(row["alpha_feasible"] == "[0,1)" and row["last_package_alpha"] == "[2/3,1)" and
            last["strict"].slack[3] == 0 and bad["strict"].slack[3] < 0,
            "Equality and an unattained supremum must have distinct endpoints")

    sale = Box(artificial(100, 85, [("A", 1, 10, 0, 10), ("B", 1, 5, -1, 5)]), "mark")
    _, first, last, bad = scan(sale)
    require(not sale.failures(sale.opening, "strict") and last["strict"] is None and
            last["no_deeper"] is None and first == bad["strict"] and first.slack[3] == F("-0.00015"),
            "Selling another security can violate an already tight cap solely through the fee")
    adverse = sale.witness(first, 3, "strict")
    require(adverse["signed_execution"] == {"B": -1} and adverse["commission_on_sales"] == F(".0015"),
            "Sale commission witness changed")

    excess = Box(artificial(100, 88, [("A", 1, 12, 0, 12)]), "mark")
    _, first, last, bad = scan(excess)
    require(last["strict"] is None and bad["strict"] == first and first.slack[3] == -2 and
            last["no_deeper"].alpha == 1 and bad["no_deeper"] is None,
            "A zero execution must fail a strict cap exceeded at inception")

    unequal = Box(artificial(100, 85, [("A", 1, 11, 0, 11), ("B", 1, 4, 0, 4), ("C", 0, 8, 1, 8)]), "mark")
    require(unequal.bounds[3].threshold("no_deeper") == -1 and unequal.bounds[5].threshold("no_deeper") == 0,
            "Weak thresholds must be individual USD floors")

    bad_orders = Box(artificial(100, 3, [("A", 0, 4, 1, 4), ("B", 1, 5, -2, 5)]), "mark")
    end = list(bad_orders.steps())[-1]
    require({"cash", "short/B"} <= set(failure_names(bad_orders, end, "strict")),
            "An unusable sale receivable cannot fund a purchase or cure a short")

    small = artificial(120, 99, [("A", 2, 6, -2, "5.70"), ("B", 1, 9, 2, "9.45"), ("C", 0, 7, 4, "7.35")])
    checked = 0
    for mode in PRICE_MODES:
        box = Box(small, mode)
        steps = list(box.steps())
        for s in steps:
            values = [box.fill_metrics(tuple(i * j for i, j in zip(counts, box.signs, strict=True)))
                      for counts in product(*(range(q + 1) for q in s.sizes))]
            require(tuple(map(min, zip(*values, strict=True))) == s.slack, "Integer box endpoints differ from brute force")
            checked += len(values)
        require(next(step.changed_buy_lines for step in steps if step.alpha == F(1, 2)) == 2,
                "Coincident jumps were applied separately")
    return {"exact_equality": "pass", "open_supremum": "pass", "zero_fills": "pass",
            "sales_commission_only": "pass", "cash_without_sale_proceeds": "pass",
            "short_sale": "pass", "weak_name_floors": "pass", "joint_jumps": "pass",
            "synthetic_integer_fill_vectors": checked}


def worst_b(case, boxes):
    require((case["model"], case["day"], case["rule"]) == ("B", "2020-11-30", "archive"), "Wrong B case")
    require((case["nav"], case["cash"], case["equity"], case["sent_reserve"]) ==
            tuple(map(F, ("118956.492126", "31311.712126", "87516.03", "31023.324206"))),
            "B starting monetary control differs from HQ")
    result = {}
    for mode, box in boxes.items():
        worst = Step(F(1), box.base_sizes, box.evaluate_sizes(box.base_sizes))
        minimum = box.witness(worst, 2, "strict")
        q = minimum["signed_execution"]
        require(q and min(q.values()) > 0 and minimum["total_stock_after"] == F("117054.26"),
                "Expected the all-buys and no-sales B witness")
        if mode == "mark":
            require(minimum["slack"] == F("-21896.1554744") and
                    box.fill_metrics(box.original)[2] == F("44099.69172"),
                    "B mark worst or full control differs from HQ")
        result[mode] = minimum
    return {"state": prefix(case), "nav": case["nav"], "cash": case["cash"], "equity": case["equity"],
            "reserve_limit": case["sent_reserve"], "minima": result,
            "full_submission_at_mark_risky_slack": boxes["mark"].fill_metrics(boxes["mark"].original)[2]}


def evaluate(packages):
    kinds = Counter((c["model"], c["rule"]) for c in packages)
    require(kinds == {("H", "archive"): 12, ("B", "archive"): 12, ("M", "archive"): 12, ("M", "hold"): 12},
            "Unexpected fixed-state budget")
    baseline, frontiers, jumps = [], [], []
    witnesses, outcomes = {}, Counter()
    b_control = None
    for case in packages:
        boxes = {mode: Box(case, mode) for mode in PRICE_MODES}
        baseline.extend(audit_baseline(case, boxes))
        if (case["model"], case["day"], case["rule"]) == ("B", "2020-11-30", "archive"):
            b_control = worst_b(case, boxes)
        for mode, box in boxes.items():
            event_rows, first, last, bad = scan(box)
            jumps.extend(event_rows)
            for criterion in CRITERIA:
                summary, proof = summarize(box, first, last[criterion], bad[criterion], criterion)
                frontiers.append(summary)
                ref = "/".join((case["model"], case["day"], case["rule"], mode, criterion))
                witnesses[ref] = proof
                outcomes[(case["rule"], mode, criterion, summary["status"])] += 1
    require(len(frontiers) == len(witnesses) == 192 and len(baseline) == 288 and b_control is not None,
            "Unexpected fixed-case or baseline output size")
    same_alpha = sum(
        (a["alpha_feasible"], a["last_package_alpha"]) == (b["alpha_feasible"], b["last_package_alpha"])
        for a, b in zip(frontiers[::2], frontiers[1::2], strict=True)
    )
    return {
        "baseline.csv": csv_bytes(baseline), "frontiers.csv": csv_bytes(frontiers),
        "jumps.csv": csv_bytes(jumps), "witnesses.json": encode(witnesses), "B_2020-11-30.json": encode(b_control),
    }, {
        "packets": len(packages), "packet_price_pairs": len(frontiers) // 2, "baseline_rows": len(baseline),
        "tested_alpha_points_including_zero": len(jumps), "frontier_rows": len(frontiers),
        "same_strict_and_weak_alpha_intervals": same_alpha,
        "counts": {"/".join(key): value for key, value in sorted(outcomes.items())},
    }


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    require(__debug__, "Run with checks enabled")
    manifest = HERE / "manifest.json"
    frozen = read(manifest)
    root = args.root.resolve()
    verify_hashes(root, frozen["files_sha256"])
    cases = load(root, manifest_verified=True)
    synthetic = controls()
    artifacts, summary = evaluate(cases)
    artifacts["receipt.json"] = encode({
        "base": frozen["base"], "start": frozen["start"], "manifest_sha256": digest(manifest.read_bytes()),
        **summary, "controls": synthetic, "optimizer_calls": 0, "engine_calls": 0,
        "output_sha256": {name: digest(raw) for name, raw in artifacts.items()},
    })
    for name, data in artifacts.items():
        path = args.out / name
        if args.check:
            require(path.read_bytes() == data, f"Changed artifact: {name}")
        else:
            with path.open("xb") as file:
                file.write(data)
    print(f'{summary["packets"]} packages / {summary["packet_price_pairs"]} price cases / '
          f'{summary["tested_alpha_points_including_zero"]} exact alpha points')
    print(f'{summary["baseline_rows"]} HQ rows matched; both criteria and first-failure witnesses saved')
    for key, value in summary["counts"].items():
        print(key, value)
    print("Optimizer calls 0; trading engine calls 0")


if __name__ == "__main__":
    run()
