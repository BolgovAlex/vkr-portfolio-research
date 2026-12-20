"""R19 Sol 1: match archived lots to certificates and separate the cash check"""

import argparse
from collections import Counter, defaultdict
import csv
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from cash import ZERO, Interval, cent_limit, compatible_cash, overlap, quantity_ranges, require
import kelly
import markowitz
from rule import CASES, choose, floor_qty, sensitivity


PACKETS = "research/hq_reviews/r17/packets.csv"
KELLY = "S09_M4/lots.csv"
MARKOWITZ = "research/mop_dynamic_policy/markowitz_kkt_n3/results/lots.csv"
BOUNDARY = "S09_M2/boundary.json"
MODELS = ("H", "B", "M")
FROZEN_MANIFEST_SHA256 = "c1cdd0d79ab8a41ca28fb5b2412461a1954209fc62e1e245043da6429803a133"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       default=str, allow_nan=False) + "\n").encode()


def csv_bytes(rows, columns=None):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns or list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def check_pins(root, frozen):
    for name, expected in (frozen["files_sha256"] | frozen["scope_sha256"]).items():
        path = root / name
        require(path.is_file(), f"Input missing before parsing: {name}")
        with path.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
        require(actual == expected, f"SHA-256 mismatch before parsing: {name}: expected={expected} actual={actual}")


def key_fields(key):
    return dict(zip(("model", "signal", "security_id"), key, strict=True))


def read_packets(root):
    archive, hold = {}, {}
    with (root / PACKETS).open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = row["model"], row["signal"], row["security_id"]
            require(row["rule"] in ("archive", "hold") and key[0] in MODELS and
                    (row["rule"] != "hold" or key[0] == "M"), f"Unexpected R17 packet: {key}")
            dest = archive if row["rule"] == "archive" else hold
            require(key not in dest, f"Duplicate R17 key: {key}")
            values = {
                "held": int(row["held"]), "mark": F(row["mark"]), "raw": int(row["raw"]),
                "sent": int(row["sent"]), "limit": F(row["limit"]) if row["limit"] else None,
            }
            require(values["held"] >= 0 and values["held"] + values["raw"] >= 0
                    and values["held"] + values["sent"] >= 0, f"R17 creates a negative position: {key}")
            require(values["limit"] == cent_limit(values["sent"], values["mark"]), f"Invalid R17 cent limit: {key}")
            dest[key] = values
    require(len(archive) == 666 and set(hold) == {k for k in archive if k[0] == "M"},
            "Unexpected archive or M hold key support")
    return archive, hold


def source_for(key):
    return MARKOWITZ if key[0] == "M" else KELLY


def mismatch(e, archive):
    comparators = {
        "held": archive["held"], "mark": archive["mark"], "archive_raw": archive["raw"],
        "archive_sent": archive["sent"], "archive_limit": archive["limit"],
        "archive_target": archive["held"] + archive["raw"],
    }
    for field, expected in comparators.items():
        value = e.get(field)
        if value != expected:
            return f"{field}: R17={expected} certificate={value}"
    return ""


def nav_interval(group):
    """Compatibility of N3 certified weights and cells, not recovery of true NAV"""
    interval = Interval(ZERO, None)
    for key, _, e, _, _ in group:
        weights = e.get("weights", {})
        for case in CASES:
            w, q = weights.get(case), e.get("lots", {}).get(case)
            if w is None or q is None:
                continue
            if w == 0:
                require(q == 0, f"{key} {case}: a zero weight cannot have a positive certified lot")
            else:
                interval = overlap(interval, Interval(q * e["mark"] / w, (q + 1) * e["mark"] / w))
                require(interval is not None, f"{key} {case}: the certified cells admit no common NAV")
    return interval


def state_nav(group):
    nav = None
    for key, _, e, _, _ in group:
        candidate = e.get("nav_exact")
        if candidate is not None:
            require(nav is None or candidate == nav, f"{key}: conflicting NAV anchors: {nav} and {candidate}")
            nav = candidate
    bounds = nav_interval(group)
    require(nav is None or bounds.includes(nav), f"Anchored NAV {nav} outside certified cells {bounds.label()}")
    return nav, bounds


def parts(value):
    return ("", "") if value is None else (F(value).numerator, F(value).denominator)


def normalize_packets(archive, hold, evidence):
    by_state, first = defaultdict(list), {}
    for key, a in sorted(archive.items()):
        model, signal, _ = key
        e = evidence.get(key)
        if e is None:
            e = {"classification": "UNKNOWN", "proof_status": "UNKNOWN",
                 "reason": "missing_certificate_key", "held": a["held"], "mark": a["mark"]}
        contrary = mismatch(e, a) if "archive_raw" in e else ""
        if contrary:
            status, target, reason = "UNKNOWN", None, "archive_proof_disagreement: " + contrary
        else:
            status, target, reason = choose(e)
            if target is not None and (status, target) != (e.get("source_rule"), e.get("source_quantity")):
                status, target, reason = "UNKNOWN", None, "the_common_rule_differs_from_the_original_certified_control"
        m = hold.get(key)
        if target is not None and m is not None:
            expected = (a["held"], a["mark"], target - a["held"], e["control_sent"], e["control_limit"])
            if tuple(m[k] for k in ("held", "mark", "raw", "sent", "limit")) != expected:
                status, target, reason = "UNKNOWN", None, f"published_M_hold_mismatch: expected={expected} actual={m}"
        if status != "UNKNOWN" and (e.get("control_raw") != target - a["held"] or
                                    e.get("control_sent") is None):
            # The target can remain certified even when its published submission cannot be checked.
            reason += "|control_submission_missing_or_raw_mismatch"
        if status == "UNKNOWN" or "missing_or_raw_mismatch" in reason:
            first.setdefault((model, signal), {"key": key, "reason": reason})
        by_state[model, signal].append((key, a, e, (status, target), reason))
    unused = set(evidence) - set(archive)
    require(not unused, f"Certificate key absent from R17: {min(unused) if unused else ''}")
    return by_state, first


def position_output(key, archive, e, decision, reason, frozen):
    status, q = decision
    source = source_for(key)
    archived_ratio = e.get("archived_shares")
    archived_num, archived_den = parts(archived_ratio)
    gap_num, gap_den = parts(archived_ratio - archive["held"] if archived_ratio is not None else None)
    lo_num, lo_den = parts(e.get("shares_lower"))
    hi_num, hi_den = parts(e.get("shares_upper"))
    lots = e.get("lots", {})
    text = e.get("nominal_text", {})
    quantities = e.get("shares_by_case", {})
    weights = e.get("weights", {})
    variants = {}
    for method, representation in CASES:
        case = (method, representation)
        label = f"{method}_{representation}"
        sn, sd = parts(quantities.get(case))
        wn, wd = parts(weights.get(case))
        variants.update({
            f"{label}_lots": lots.get(case), f"{label}_binary64_text_lots": text.get(case),
            f"{label}_shares_numerator": sn, f"{label}_shares_denominator": sd,
            f"{label}_weight_numerator": wn, f"{label}_weight_denominator": wd,
        })
    archived_q = archive["held"] + archive["raw"]
    is_sensitive = sensitivity(e, q) if status != "UNKNOWN" else {
        "current_representation_changes_lot": None, "interpolation_changes_lot": None,
        "text_changes_corresponding_lot": None, "text_differs_from_rule": None,
    }
    return {
        **key_fields(key), "source": source, "source_sha256": frozen["files_sha256"][source],
        "ticker": e.get("ticker"), "classification": e["classification"], "rule_status": status,
        "reason": reason, "held_shares": archive["held"], "mark_usd": archive["mark"],
        "archive_target_shares": archived_q, "archive_raw_signed": archive["raw"],
        "archive_sent_signed": archive["sent"], "archive_limit_usd": archive["limit"],
        "archived_shares_numerator": archived_num, "archived_shares_denominator": archived_den,
        "archive_gap_to_held_numerator": gap_num, "archive_gap_to_held_denominator": gap_den,
        "certified_shares_lower_numerator": lo_num, "certified_shares_lower_denominator": lo_den,
        "certified_shares_upper_numerator": hi_num, "certified_shares_upper_denominator": hi_den,
        "nav_exact_usd": e.get("nav_exact"), "minimum_hold_margin": e.get("margin_min"),
        "published_near_r15": int(e["near_r15"]) if e.get("near_r15") is not None else None,
        **variants, **is_sensitive,
        "target_shares": q, "target_denominator": 1 if q is not None else None,
        "share_cell_left_inclusive": q, "share_cell_right_exclusive": q + 1 if q is not None else None,
        "control_raw_signed": q - archive["held"] if q is not None else None,
        "published_control_sent_signed": e.get("control_sent"), "published_control_limit_usd": e.get("control_limit"),
        "control_sent_min_from_archive_cash": None, "control_sent_max_from_archive_cash": None,
        "cash_status": "NOT_CHECKED", "raw_changed": None, "sent_changed": None,
    }


def state_cash(group):
    """Prove compatibility and see whether the archive alone fixes the control submission"""
    marks = {key[2]: a["mark"] for key, a, _, _, _ in group}
    old_raw = {key[2]: a["raw"] for key, a, _, _, _ in group}
    old_sent = {key[2]: a["sent"] for key, a, _, _, _ in group}
    raw = {key[2]: decision[1] - a["held"] for key, a, _, decision, _ in group}
    sent = {key[2]: e["control_sent"] for key, _, e, _, _ in group}
    for key, _, e, _, _ in group:
        require(e["control_limit"] == cent_limit(sent[key[2]], marks[key[2]]),
                f"{key}: published control cent limit disagrees")
    old_reserve, old_cash = compatible_cash(old_raw, old_sent, marks)
    new_reserve, new_cash = compatible_cash(raw, sent, marks)
    allowed = overlap(old_cash, new_cash)
    require(allowed is not None, f"Archive cash {old_cash.label()} and control cash {new_cash.label()} do not intersect")
    qty = quantity_ranges(raw, new_reserve, old_cash)
    for k, (low, high) in qty.items():
        require(low <= sent[k] <= high, f"Published control is outside the archive-compatible range: {k}")
    entirely_implied = all(lo == hi == sent[k] for k, (lo, hi) in qty.items())
    return {
        "archive_raw_reserve_usd": old_reserve, "control_raw_reserve_usd": new_reserve,
        "archive_cash_lower_usd": old_cash.lower, "archive_cash_upper_exclusive_usd": old_cash.upper,
        "control_cash_lower_usd": new_cash.lower, "control_cash_upper_exclusive_usd": new_cash.upper,
        "intersection_cash_lower_usd": allowed.lower, "intersection_cash_upper_exclusive_usd": allowed.upper,
        "archive_cash_interval": old_cash.label(), "control_cash_interval": new_cash.label(),
        "joint_cash_interval": allowed.label(), "control_submission_implied_by_archive_cash": int(entirely_implied),
    }, qty


def states_and_positions(groups, first, frozen):
    positions, states, unresolved, representation, stops, measurements = [], [], [], [], [], []
    for (model, signal), group in sorted(groups.items()):
        state = {"model": model, "signal": signal}
        reason = first.get((model, signal))
        rows = [position_output(key, a, e, decision, why, frozen) for key, a, e, decision, why in group]
        nav_exact, bounds = None, None
        cash = {
            "archive_raw_reserve_usd": None, "control_raw_reserve_usd": None, "archive_cash_lower_usd": None,
            "archive_cash_upper_exclusive_usd": None, "control_cash_lower_usd": None,
            "control_cash_upper_exclusive_usd": None, "intersection_cash_lower_usd": None,
            "intersection_cash_upper_exclusive_usd": None, "archive_cash_interval": None,
            "control_cash_interval": None, "joint_cash_interval": None,
            "control_submission_implied_by_archive_cash": None,
        }
        try:
            if reason is None and model == "M":
                nav_exact, bounds = state_nav(group)
                if nav_exact is None:
                    measurements.append({**state, "quantity": "exact_nav_usd", "status": "UNKNOWN",
                                         "source": MARKOWITZ, "reason": "no_exact_nav_anchor_in_the_permitted_inputs",
                                         "bound": bounds.label()})
            if reason is None:
                cash, quantities = state_cash(group)
        except ValueError as err:
            reason = {"key": (model, signal, ""), "reason": str(err)}
        measurements.append({**state, "quantity": "exact_settled_cash_usd", "status": "UNKNOWN",
                             "source": PACKETS, "reason": "only_order_implied_cash_bounds_are_available",
                             "bound": cash["joint_cash_interval"]})
        if reason is None:
            for row in rows:
                lo, hi = quantities[row["security_id"]]
                row.update(
                    control_sent_min_from_archive_cash=lo, control_sent_max_from_archive_cash=hi,
                    cash_status="IMPLIED" if lo == hi else "COMPATIBLE_NOT_UNIQUE",
                    raw_changed=int(row["control_raw_signed"] != row["archive_raw_signed"]),
                    sent_changed=int(row["published_control_sent_signed"] != row["archive_sent_signed"]),
                )
        else:
            stops.append({**key_fields(reason["key"]), "status": "STOP", "reason": reason["reason"]})
            for row in rows:
                row["cash_status"] = "STOP"
        for row in rows:
            if row["rule_status"] == "UNKNOWN" or row["cash_status"] == "STOP":
                unresolved.append({**key_fields((model, signal, row["security_id"])),
                                   "status": "UNKNOWN" if row["rule_status"] == "UNKNOWN" else "STOP",
                                   "scope": "target" if row["rule_status"] == "UNKNOWN" else "submission",
                                   "reason": row["reason"] if row["rule_status"] == "UNKNOWN" else reason["reason"]})
            elif row["cash_status"] == "COMPATIBLE_NOT_UNIQUE":
                unresolved.append({**key_fields((model, signal, row["security_id"])),
                                   "status": "UNKNOWN", "scope": "submission",
                                   "reason": "archive_compatible_cash_does_not_identify_the_control_submission"})
        sensitive = [row for row in rows if row["text_differs_from_rule"]
                     or row["current_representation_changes_lot"] or row["interpolation_changes_lot"]]
        for row in sensitive:
            representation.append({k: row[k] for k in (
                    "model", "signal", "security_id", "ticker", "rule_status", "target_shares",
                    "current_representation_changes_lot", "interpolation_changes_lot",
                    "text_changes_corresponding_lot", "text_differs_from_rule",
            )} | {"status": "REPRESENTATION_CONVENTION_REQUIRED",
                  "reason": "freeze_physical_hold_transport_or_the_proved_cell"})
        states.append({
            **state, "status": "STOP" if reason else "VERIFIED", "keys": len(rows),
            "hold": sum(r["rule_status"] == "HOLD" for r in rows),
            "cell": sum(r["rule_status"] == "CELL" for r in rows),
            "unknown_targets": sum(r["rule_status"] == "UNKNOWN" for r in rows),
            "representation_convention_rows": len(sensitive),
            "archive_orders": sum(r["archive_sent_signed"] != 0 for r in rows),
            "control_orders": sum(r["published_control_sent_signed"] != 0 for r in rows) if not reason else None,
            "raw_changes": sum(r["raw_changed"] for r in rows) if not reason else None,
            "sent_changes": sum(r["sent_changed"] for r in rows) if not reason else None,
            "exact_nav_usd": nav_exact,
            "mathematical_nav_interval": bounds.label() if bounds else None,
            "first_difference": reason["reason"] if reason else "",
            **cash,
        })
        positions.extend(rows)
    return positions, states, unresolved, representation, stops, measurements


def checkpoints(root, positions, evidence, stops):
    rows = {(r["model"], r["signal"], r["security_id"]): r for r in positions}
    stop_states = {(r["model"], r["signal"]) for r in stops}
    arithmetic = []
    for signal, ticker, share_id, before, after in (
        ("2019-12-31", "FE", "CUSIP.337932107", 149, 148),
        ("2020-04-30", "CHRW", "CUSIP.12541W209", 88, 87),
    ):
        key = ("H", signal, share_id)
        row = rows[key]
        if key[:2] in stop_states:
            arithmetic.append({**key_fields(key), "ticker": ticker, "status": "STOP"})
            continue
        require((row["ticker"], row["rule_status"], row["archive_target_shares"], row["target_shares"]) ==
                (ticker, "CELL", before, after), f"Named Kelly checkpoint differs: {key}")
        require(all(row[f"{a}_{b}_lots"] == after for a, b in CASES), f"Kelly checkpoint cells disagree: {key}")
        arithmetic.append({
            **key_fields(key), "ticker": ticker, "status": "VERIFIED", "before": before, "after": after,
            "archive_raw": row["archive_raw_signed"], "control_raw": row["control_raw_signed"],
            "archive_sent": row["archive_sent_signed"], "control_sent": row["published_control_sent_signed"],
            "shares_lower": evidence[key]["shares_lower"], "shares_upper": evidence[key]["shares_upper"],
            "source": KELLY, "method_boundary": "S09_M5/METHOD.md",
        })
    january = markowitz.january(root, evidence) if ("M", "2020-01-31") not in stop_states else []
    require(len(january) == 3 or ("M", "2020-01-31") in stop_states, "Missing three January witnesses")
    return {"kelly": arithmetic, "markowitz_january": january, "january_source": BOUNDARY}


def controls():
    e = {
        "proof_status": "CERTIFIED", "classification": "BUY", "held": 2, "proven_hold": False,
        "lots": dict.fromkeys(CASES, 3), "shares_lower": F(3), "shares_upper": F(7, 2),
    }
    tiny = F(1, 10**30)
    require(tuple(map(floor_qty, (3 - tiny, F(3), 3 + tiny, 4 - tiny, F(4), 4 + tiny))) == (2, 3, 3, 3, 4, 4),
            "Half-open exact walls changed")
    require(choose(e)[:2] == ("CELL", 3) and choose(e | {"shares_upper": F(4)})[0] == "UNKNOWN",
            "A common certified cell must reject the right wall")
    require(choose(e | {"lots": dict.fromkeys(CASES[:-1], 3)})[0] == "UNKNOWN", "Missing representation admitted")
    hold = e | {"held": 3, "classification": "HOLD", "proven_hold": True, "margin_min": tiny,
                "shares_by_case": {case: F(3) for case in CASES if case[1] == "exact"},
                "lots": {case: 3 if case[1] == "exact" else 2 for case in CASES}}
    require(choose(hold)[:2] == ("HOLD", 3) and choose(hold | {"proven_hold": False})[0] == "UNKNOWN" and
            choose(hold | {"margin_min": ZERO})[0] == "UNKNOWN" and
            choose(hold | {"shares_by_case": {("separate", "exact"): F(3)}})[0] == "UNKNOWN",
            "Nearness or a zero margin must not substitute for strict hold proof")
    require(choose(e | {"held": 0, "lots": dict.fromkeys(CASES, 0), "shares_lower": ZERO,
                       "shares_upper": ZERO})[:2] == ("CELL", 0), "Zero cell rejected")
    require(choose(e | {"held": 7, "classification": "EXIT", "lots": dict.fromkeys(CASES, 0),
                       "shares_lower": ZERO, "shares_upper": ZERO})[:2] == ("CELL", 0), "Exit cell rejected")
    raw, sent, marks = {"A": 2, "B": -7}, {"A": 1, "B": -7}, {"A": F(10), "B": F("13.42")}
    amount, interval = compatible_cash(raw, sent, marks)
    require(interval == Interval(amount / 2, amount) and quantity_ranges(raw, amount, interval) ==
            {"A": (1, 1), "B": (-7, -7)}, "Cash right wall must remain open and never trim a sale")
    require(overlap(Interval(F(1), F(2)), Interval(F(2), F(3))) is None,
            "Touching cash intervals cannot share their excluded right wall")
    return {
        "left_and_right_walls": "pass", "four_certificates_required": "pass",
        "strict_hold_vs_nearness": "pass", "zero_and_exit": "pass",
        "cash_right_wall_sales_and_overlap": "pass",
    }


def evaluate(root, frozen):
    archive, hold = read_packets(root)
    evidence = kelly.load(root)
    evidence.update(markowitz.load(root))
    groups, first = normalize_packets(archive, hold, evidence)
    require(len(groups) == 36 and all(sum(k[0] == model for k in groups) == 12 for model in MODELS),
            "State support differs from the frozen US calendar")
    have_dates = sorted({key[1] for key in groups})
    require(len(have_dates) == 12 and [have_dates[0], have_dates[-1]] == frozen["date_range"],
            "Signal horizon differs from the registered twelve dates")
    positions, states, unresolved, repr_rows, stops, measurements = states_and_positions(groups, first, frozen)
    proof = controls()
    artifacts = {
        "lots.csv": csv_bytes(positions), "states.csv": csv_bytes(states),
        "checkpoints.json": encode(checkpoints(root, positions, evidence, stops)),
        "unresolved.csv": csv_bytes(unresolved, ("model", "signal", "security_id", "status", "scope", "reason")),
        "representation.csv": csv_bytes(repr_rows, ("model", "signal", "security_id", "ticker", "rule_status",
                                                    "target_shares", "current_representation_changes_lot",
                                                    "interpolation_changes_lot", "text_changes_corresponding_lot",
                                                    "text_differs_from_rule", "status", "reason")),
        "stops.csv": csv_bytes(stops, ("model", "signal", "security_id", "status", "reason")),
        "unknown_measurements.csv": csv_bytes(measurements),
    }
    totals = {}
    for m in MODELS:
        q = [r for r in positions if r["model"] == m]
        s = [r for r in states if r["model"] == m]
        sum_points = lambda field: sum(r[field] or 0 for r in q)
        totals[m] = {
            "keys": len(q), "rule": dict(Counter(r["rule_status"] for r in q)),
            "archive_orders": sum(r["archive_orders"] for r in s),
            "control_orders": sum(r["control_orders"] or 0 for r in s),
            "raw_changes": sum_points("raw_changed"), "sent_changes": sum_points("sent_changed"),
            "current_representation_changes_lot": sum_points("current_representation_changes_lot"),
            "interpolation_changes_lot": sum_points("interpolation_changes_lot"),
            "text_changes_corresponding_lot": sum_points("text_changes_corresponding_lot"),
            "text_differs_from_rule": sum_points("text_differs_from_rule"),
            "representation_convention_rows": sum(r["model"] == m for r in repr_rows),
        }
    return artifacts, {
        "states": len(states), "verified_states": sum(r["status"] == "VERIFIED" for r in states),
        "keys": len(positions), "kelly_key_evidence": sum(k[0] in ("H", "B") for k in evidence),
        "markowitz_proof_rows": sum(r.get("proof_rows", 0) for r in evidence.values()),
        "control_submission_implied_states": sum(r["control_submission_implied_by_archive_cash"] or 0 for r in states),
        "unknown_targets": sum(r["rule_status"] == "UNKNOWN" for r in positions),
        "unknown_measurements": dict(Counter(r["quantity"] for r in measurements)),
        "representation_convention_rows": len(repr_rows), "stopped_states": len(stops),
        "totals": totals, "synthetic_checks": proof, "optimizer_calls": 0, "trading_engine_calls": 0,
    }


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=HERE / "output")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    require(__debug__, "Run with checks enabled")
    root = args.root.resolve()
    if not args.check:
        args.out.mkdir(parents=True, exist_ok=True)
    manifest_hash = None
    try:
        manifest = (HERE / "manifest.json").read_bytes()
        manifest_hash = digest(manifest)
        require(manifest_hash == FROZEN_MANIFEST_SHA256, "The registered R19 manifest has changed")
        frozen = json.loads(manifest)
        check_pins(root, frozen)
        artifacts, summary = evaluate(root, frozen)
    except (OSError, ValueError, KeyError) as err:
        if not args.check:
            with (args.out / "STOP_input_or_contract.json").open("xb") as file:
                file.write(encode({"status": "STOP", "reason": str(err), "manifest_sha256": manifest_hash}))
        raise
    artifacts["receipt.json"] = encode({
        "start": frozen["start"], "input_snapshot": frozen["input_snapshot"], "manifest_sha256": manifest_hash,
        **summary, "output_sha256": {name: digest(raw) for name, raw in artifacts.items()},
    })
    for name, data in artifacts.items():
        path = args.out / name
        if args.check:
            require(path.read_bytes() == data, f"Changed artifact: {name}")
        else:
            with path.open("xb") as file:
                file.write(data)
    print(f'{summary["states"]} US decision states, {summary["keys"]} keys; stopped {summary["stopped_states"]}')
    for model, result in summary["totals"].items():
        print(model, json.dumps(result, sort_keys=True))
    print("All pinned inputs and archived packets linked; exact cash is not imputed")
    print("Optimizer calls 0; trading engine calls 0")


if __name__ == "__main__":
    run()
