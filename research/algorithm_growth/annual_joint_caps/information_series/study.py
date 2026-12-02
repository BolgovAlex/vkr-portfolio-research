"""Exact information and refusal-timing contrasts on the saved M05 account books."""

from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import pairwise, product
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BOOKS = HERE.parent
sys.path.insert(0, str(BOOKS))

from assess import check_support, law_for, metrics, study_spec, tail
from curves import allocation, at_most, difference, extremal_curve, maximum, value


HALF = Q(1, 2)


def verified_inputs(plan):
    data = {}
    for name, expected in plan["evidence"].items():
        raw = (BOOKS / name).read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f"Frozen input hash differs: {name}")
        data[name] = raw
    return data


def partitions(calibration):
    groups = {name: defaultdict(list) for name in ("independent", "first_sign", "full_path")}
    first_returns = {}
    for row in calibration["regimes"]:
        mode, levels = row["id"], row["levels"]
        if len(levels) != 253 or levels[0] != 1:
            raise ValueError("Unexpected calibration path or opening level")
        first = Q(str(levels[1])) / Q(str(levels[0])) - 1
        direction = "negative" if first < 0 else "positive" if first > 0 else "zero"
        groups["independent"]["all"].append(mode)
        groups["first_sign"][direction].append(mode)
        digest = sha256(json.dumps(levels, separators=(",", ":")).encode()).hexdigest()
        groups["full_path"][digest].append(mode)
        first_returns[mode] = first
    return {name: dict(sorted(parts.items())) for name, parts in groups.items()}, first_returns


def causal_receipt(calibration, groups, first_returns, dates, methods, caps, profile):
    # The first-sign partition ignores scenario IDs and any price after the first following close.
    recoded = {
        "regimes": [
            {"id": 100 + 11 * row["id"], "levels": row["levels"][:2] + row["levels"][2:][::-1]}
            for row in reversed(calibration["regimes"])
        ]
    }
    altered, _ = partitions(recoded)
    expected = {key: sorted(100 + 11 * mode for mode in members)
                for key, members in groups["first_sign"].items()}
    assert {key: sorted(members) for key, members in altered["first_sign"].items()} == expected

    receipts = {}
    for origin, reports in dates.items():
        first = reports[0]
        all_affected = {day for case in first["masks"].values() for day in case["dates"]}
        first_close = first["scheduled_exec"][origin]
        first_refusal = min(all_affected)
        first_affected_signal = min(signal for signal, day in first["scheduled_exec"].items() if day in all_affected)
        assert origin < first_close < first_affected_signal < first_refusal
        book_checks = 0
        for method, cap in product(methods, caps):
            key = f"{profile}/{method}/{cap}"
            hashes = {book["first_orders_sha256"] for report in reports for book in report["results"][key].values()}
            assert len(hashes) == 1
            book_checks += sum(len(report["results"][key]) for report in reports)
        receipts[origin] = {
            "first_following_close": first_close,
            "first_affected_signal": first_affected_signal,
            "first_possible_refusal": first_refusal,
            "first_order_hashes_cross_checked": book_checks,
            "prior_full_account_prefix_checks_recorded": sum(report["prefix_checks"] for report in reports),
        }
    return {
        "first_sign_invariant_to_future_levels_and_id_relabeling": True,
        "distinct_first_values_already_identify_each_path": len(set(first_returns.values())) == len(first_returns),
        "calendars": receipts,
    }


def book_losses(reports, key, haircut):
    return {
        report["mode"]: {
            case: Q(book["loss_usd"]) + haircut * Q(book["retained_equity_usd"])
            for case, book in report["results"][key].items() if book["complete"]
        }
        for report in reports
    }


def slopes(parts, masses, direction):
    return {
        name: (
            sum(masses[mode] for mode in modes),
            sum(masses[mode] * direction[mode] for mode in modes) / sum(masses[mode] for mode in modes),
        )
        for name, modes in parts.items()
    }


def witness_law(losses, masses, parts, named_groups, family, q, favor_upper):
    chosen = allocation(named_groups, q, maximize=favor_upper)
    law = []
    for group, modes in parts.items():
        probability = chosen[group] / named_groups[group][0]
        for mode in modes:
            candidates = [("base", 1 - probability), *((case, probability / 2) for case in family)]
            for case, conditional_mass in candidates:
                if conditional_mass:
                    law.append((losses[mode][case], masses[mode] * conditional_mass))
    assert sum(weight for _, weight in law) == 1
    return law


def risk_witness(law, curve, q, loss_limit, confidence):
    assert sum(weight for loss, weight in law if loss > loss_limit) == value(curve, q)
    return tail(law, confidence)[0]


def var_phases(law_at, curve, confidence, checkpoints):
    knots = set(checkpoints)
    for (left, _), (right, _) in pairwise(curve):
        low, high = law_at(left), law_at(right)
        for loss in {loss for loss, _ in low + high}:
            cdf_left = sum(weight for mark, weight in low if mark <= loss)
            cdf_right = sum(weight for mark, weight in high if mark <= loss)
            if min(cdf_left, cdf_right) < confidence < max(cdf_left, cdf_right):
                knots.add(left + (right-left) * (confidence-cdf_left) / (cdf_right-cdf_left))
    knots = sorted(knots)
    return {
        "at_q": [(q, tail(law_at(q), confidence)[0]) for q in knots],
        "on_open_intervals": [(left, right, tail(law_at((left+right)/2), confidence)[0])
                              for left, right in pairwise(knots)],
    }


def risk_envelope(losses, masses, parts, family, limit, alpha):
    baseline = {mode: Q(cases["base"] > limit) for mode, cases in losses.items()}
    active = {mode: sum(Q(cases[case] > limit) for case in family) / 2 for mode, cases in losses.items()}
    intercept = sum(masses[mode] * value for mode, value in baseline.items())
    groups = slopes(parts, masses, {mode: active[mode] - baseline[mode] for mode in masses})
    lower = extremal_curve(groups, intercept, maximize=False)
    upper = extremal_curve(groups, intercept)
    admitted = at_most(upper, alpha)
    breakpoints = {HALF, *(q for q, _ in lower), *(q for q, _ in upper), *(q for span in admitted for q in span)}
    result = {"lower": lower, "upper": upper, "passing_closed_intervals": admitted}
    for name, curve in (("lower", lower), ("upper", upper)):
        favor_upper = name == "upper"
        def law_at(q):
            return witness_law(losses, masses, parts, groups, family, q, favor_upper)
        result[name + "_law"] = {
            "allocations": [(q, allocation(groups, q, maximize=favor_upper)) for q in sorted(breakpoints)],
            "var99": var_phases(law_at, curve, 1-alpha, breakpoints),
        }
        for q in breakpoints:
            risk_witness(law_at(q), curve, q, limit, 1-alpha)
    return result, active


def grid_phases(calendar_caps, alpha):
    boundaries = {q for by_cap in calendar_caps.values()
                  for curve in by_cap.values() for span in at_most(curve, alpha) for q in span} | {Q(0), Q(1)}
    endpoints = sorted(boundaries)
    def passing(q):
        by_origin = {date: sorted(cap for cap, curve in by_cap.items() if value(curve, q) <= alpha)
                     for date, by_cap in calendar_caps.items()}
        common = sorted(set.intersection(*(set(caps) for caps in by_origin.values())))
        return {"passing_by_origin_pct": by_origin, "passing_all_pct": common,
                "selected_all_pct": max(common, default=None)}
    return {"at_q": [(q, passing(q)) for q in endpoints],
            "on_open_intervals": [(left, right, passing((left+right)/2)) for left, right in pairwise(endpoints)]}


def compare_selected_caps(first, full):
    def selected(grid, q):
        at_q = dict(grid["at_q"])
        if q in at_q:
            return at_q[q]["selected_all_pct"]
        return next(body["selected_all_pct"] for left, right, body in grid["on_open_intervals"] if left < q < right)

    def comparison(q):
        first_cap, full_cap = selected(first, q), selected(full, q)
        return {
            "first_sign_cap_pct": first_cap,
            "full_path_cap_pct": full_cap,
            "gap_percentage_points": first_cap - full_cap if first_cap is not None and full_cap is not None else None,
        }

    endpoints = sorted({q for grid in (first, full) for q, _ in grid["at_q"]})
    return {"at_q": [(q, comparison(q)) for q in endpoints],
            "on_open_intervals": [(left, right, comparison((left+right)/2))
                                  for left, right in pairwise(endpoints)]}


def calculate(plan, data):
    base, source_hash = study_spec()
    transfer = json.loads(data["transfer/protocol.json"])
    dates = {base["origin"]: json.loads(gzip.decompress(data["paths.json.gz"])),
             **json.loads(gzip.decompress(data["transfer/paths.json.gz"]))}
    if sorted(dates) != plan["calendar_origins"]:
        raise ValueError("Unregistered calendar set")
    for date, reports in dates.items():
        spec, digest = (base, source_hash) if date == base["origin"] else study_spec(BOOKS / "transfer/protocol.json", date)
        assert spec["sessions"] == plan["annual_sessions"] and spec["initial_usd"] == plan["initial_usd"]
        assert spec["commission_bps"] == plan["commission_bps_per_side"]
        assert spec["ceiling_percent"] == plan["ceiling_percent"] and set(spec["methods"]) == set(plan["methods"])
        check_support(reports, spec, digest)
    assert transfer["anchor_paths_sha256"] == plan["evidence"]["paths.json.gz"]
    calibration = json.loads(data["calibration.json"])
    classes, first_returns = partitions(calibration)
    receipts = causal_receipt(calibration, classes, first_returns, dates, plan["methods"], plan["ceiling_percent"],
                              plan["profile"])
    masses = {row["id"]: Q(row["weight"]) for row in calibration["regimes"]}
    limit = plan["loss_event_strictly_greater_than_usd"]
    alpha = Q(plan["maximum_exceedance_probability"])
    families = base["families"]

    rows, seriality = {}, {}
    for date, method, cap, haircut_str in product(dates, plan["methods"], plan["ceiling_percent"],
                                                  plan["terminal_equity_haircuts"]):
        reports = dates[date]
        key = f'{plan["profile"]}/{method}/{cap}'
        assert {report["mode"]: Q(report["market"]["weight"]) for report in reports} == masses
        haircut = Q(haircut_str)
        losses = book_losses(reports, key, haircut)
        if any(set(by_case) != set(base["access"]) for by_case in losses.values()):
            raise ValueError("Incomplete scenario books")
        for info, parts in classes.items():
            active = {}
            for family, pairs in families.items():
                env, active[family] = risk_envelope(losses, masses, parts, pairs, limit, alpha)
                rows[(date, method, cap, haircut_str, info, family)] = env
                if info == "independent":
                    baseline = metrics(law_for(reports, key, pairs, HALF), haircut, limit, 1-alpha)
                    assert value(env["lower"], HALF) == value(env["upper"], HALF) == Q(baseline["breach_upper"])
                    at_half = dict(env["upper_law"]["var99"]["at_q"])[HALF]
                    assert at_half == Q(baseline["var_usd"])
            grouped_delta = slopes(parts, masses, {mode: active["series"][mode] - active["separated"][mode]
                                                    for mode in masses})
            same_lower = extremal_curve(grouped_delta, maximize=False)
            same_upper = extremal_curve(grouped_delta)
            seriality[(date, method, cap, haircut_str, info)] = {
                "direct_lower": same_lower,
                "direct_upper": same_upper,
                "attaining_allocations": {
                    side: [(q, allocation(grouped_delta, q, maximize=side=="upper")) for q, _ in curve]
                    for side, curve in (("lower", same_lower), ("upper", same_upper))
                },
                "upper_difference_when_optimized_separately": difference(
                    rows[(date, method, cap, haircut_str, info, "series")]["upper"],
                    rows[(date, method, cap, haircut_str, info, "separated")]["upper"],
                ),
            }

    decisions = {}
    for method, haircut, info, family in product(plan["methods"], plan["terminal_equity_haircuts"], classes, families):
        decisions[f"{method}/{haircut}/{info}/{family}"] = grid_phases({
            date: {cap: rows[(date, method, cap, haircut, info, family)]["upper"] for cap in plan["ceiling_percent"]}
            for date in dates
        }, alpha)

    primary = {}
    effect_limit = Q(plan["primary_information_contrast"]["minimum_effect_probability"])
    for method, cap, haircut in product(plan["methods"], plan["ceiling_percent"], plan["terminal_equity_haircuts"]):
        upper = {info: maximum([rows[(date, method, cap, haircut, info, "series")]["upper"] for date in dates])
                 for info in ("full_path", "first_sign")}
        gap = difference(upper["full_path"], upper["first_sign"])
        primary[f"{method}/{cap}/{haircut}"] = {
            "worst_calendar_upper_gap": gap,
            "material_effect_closed_intervals": at_most(tuple((q,-risk) for q,risk in gap), -effect_limit),
        }

    manual = {}
    for info in classes:
        row = rows[("2018-04-30", "kelly", 60, "1/5", info, "series")]
        expected = {"independent": Q(91,100), "first_sign": Q(95,100), "full_path": Q(99,100)}[info]
        assert row["passing_closed_intervals"] == ((expected,Q(1)),)
        manual[info] = {"first_passing_q": expected, "upper_at_first_passing_q": value(row["upper"], expected),
                        "var99_of_upper_witness_at_first_passing_q_usd": dict(row["upper_law"]["var99"]["at_q"])[expected]}

    primary_decisions = {
        f"{method}/{haircut}": compare_selected_caps(decisions[f"{method}/{haircut}/first_sign/series"],
                                                   decisions[f"{method}/{haircut}/full_path/series"])
        for method, haircut in product(plan["methods"], plan["terminal_equity_haircuts"])
    }

    return {
        "input_sha256": plan["evidence"],
        "calibration_first_returns": first_returns,
        "groups": classes,
        "causality_receipts": receipts,
        "hand_check": manual,
        "direct_and_separate_seriality": {"/".join(map(str, key)): row for key, row in seriality.items()},
        "risk_rows": {"/".join(map(str, key)): row for key, row in rows.items()},
        "decisions_full_grid": decisions,
        "primary_contrast": primary,
        "primary_decision_gap": primary_decisions,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    protocol_bytes = (HERE / "protocol.json").read_bytes()
    plan = json.loads(protocol_bytes)
    result = {"protocol_sha256": sha256(protocol_bytes).hexdigest(), **calculate(plan, verified_inputs(plan))}
    payload = (json.dumps(result, default=str, sort_keys=True, separators=(",", ":")) + "\n").encode()
    output = HERE / "result.json.gz"
    if args.check:
        if gzip.decompress(output.read_bytes()) != payload:
            raise SystemExit("Exact decompressed result differs")
    else:
        with output.open("wb") as stream, gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as archive:
            archive.write(payload)
    print(f"{len(result['risk_rows'])} risk curves, {len(result['decisions_full_grid'])} complete grid comparisons")


if __name__ == "__main__":
    main()
