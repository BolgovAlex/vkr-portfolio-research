"""R16 N3: verify 12 fixed Markowitz decisions in the four registered representations"""

import argparse
from collections import Counter
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from certificate import FEE, candidate, certify, covariance_pivots, moments
from orders import (CTX, by_name, changed_rows, exact_lots, load_source_rule, packet, source_packet)
from sources import load


JANUARY = "2020-01-31"
HQ_LOTS = "research/hq_reviews/r15/lots.csv"
HQ_PROOF = "research/hq_reviews/r16/certificate.json"
REPRESENTATIONS = ("exact", "binary64")
INTERPOLATIONS = ("separate", "once")
WINDOW_N1 = F(4, 10**13)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       default=str, allow_nan=False) + "\n").encode()


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def check_pins(root, inputs):
    for name, expected in inputs["files_sha256"].items():
        require(digest(root / name) == expected, f"SHA-256 mismatch before loading: {name}")


def check_state(case):
    marks, held = case["marks"], case["held"]
    require(marks == case["reference_marks"] | case["holding_marks"],
            f'{case["day"]}: holding marks do not override signal references')
    equity = sum((q * marks[k] for k, q in held.items()), D(0))
    require(equity == case["marked_equity"] and
            case["cash"] + case["unsettled"] + case["receivables"] + equity == case["nav"],
            f'{case["day"]}: marked holdings and cash do not conserve NAV')
    current = case["current_weights"]["exact"]
    require(current.keys() == case["targets"].keys() == set(case["universe"]) | held.keys() and
            all(w == F(held.get(k, D(0))) * F(marks[k]) / F(case["nav"]) for k, w in current.items()),
            f'{case["day"]}: exact pretrade weights differ from priced positions')
    require(case["fee"] == D(".0003") and case["band"] == D(".05"), "Source order settings changed")


def january_matches(case, face):
    groups = {label: {case["tickers"][k] for k, value in face.labels.items() if value == label}
              for label in ("hold", "buy", "top_buy", "zero")}
    return (
        face.risky_active and not face.conflicts and
        groups["hold"] == {"PAYX", "PEP", "RSG", "VZ"} and
        groups["buy"] == {"DTE", "FE", "JNJ", "KMB", "WMT"} and
        groups["top_buy"] == {"DGX", "SYY"} and len(groups["zero"]) == 5 and
        len(case["held"].keys() - set(case["universe"])) == 4
    )


def hq_near(root):
    with (root / HQ_LOTS).open(newline="", encoding="utf-8") as file:
        return {(r["signal"], r["security_id"]): (F(r["held"]), F(r["price_usd"]),
                F(r["target_shares_minus_held"]), F(r["signed_order"]))
                for r in csv.DictReader(file) if r["series"] == "markowitz_standard"}


def count_source_near(case, submit):
    totals = {}
    for key, quantity in case["held"].items():
        price = F(case["marks"][key])
        gap = F(case["nav"]) * F(case["targets"][key]) / price - F(quantity)
        if abs(gap) < WINDOW_N1:
            totals[case["day"], key] = (F(quantity), price, gap, F(submit.get(key, (0, ""))[0]))
    return totals


def cuts(case, proof, source_rule):
    weights = {k: row["weight"] for k, row in proof["positions"].items()}
    targets = {k: D(str(float(w))) for k, w in weights.items()}
    require(sum(targets.values(), D(0)) <= 1, "Nearest binary64 weights do not pass ledger")
    exact = exact_lots(case, weights)
    exact_rows, exact_cost, exact_scale = packet(case, exact)
    binary_lots, binary_rows, binary_cost, binary_scale = source_packet(case, targets, source_rule)
    return {
        "exact": {"lots": exact, "packet": by_name(exact_rows), "reserve": exact_cost, "scale": exact_scale},
        "nearest": {"lots": binary_lots, "packet": by_name(binary_rows), "reserve": binary_cost,
                    "scale": binary_scale, "weights": targets},
    }


def position_row(case, interp, rep, key, proof, converted, archived_lots, archive):
    held = case["held"].get(key, D(0))
    old = archive.get(key, (D(0), ""))
    row = {
        "signal": case["day"], "interpolation": interp, "current_representation": rep,
        "security_id": key, "ticker": case["tickers"].get(key, ""), "held": held,
        "effective_lot_mark_usd": case["marks"][key], "status": proof["status"],
        "classification": None, "face_label": None, "hold_slack": None, "exact_target_fraction": None,
        "archive_weight": case["targets"][key], "nearest_binary64_weight": None,
        "archive_target_lots": archived_lots[key], "archive_raw_signed": archived_lots[key] - held,
        "archive_submission": old[0], "archive_limit": old[1],
        "exact_target_lots": None, "exact_raw_signed": None, "exact_submission": None, "exact_limit": None,
        "nearest_target_lots": None, "nearest_raw_signed": None, "nearest_submission": None,
        "nearest_limit": None, "failure": "|".join(sorted({item["check"] for item in proof["errors"]})),
    }
    if converted is None:
        return row
    detail = proof["positions"][key]
    exact, nearest = converted["exact"], converted["nearest"]
    exact_order = exact["packet"].get(key, (D(0), ""))
    nearest_order = nearest["packet"].get(key, (D(0), ""))
    row.update({
        "classification": detail["classification"], "face_label": detail["face_label"],
        "hold_slack": detail.get("hold_slack"), "exact_target_fraction": detail["weight"],
        "nearest_binary64_weight": nearest["weights"][key],
        "exact_target_lots": exact["lots"][key], "exact_raw_signed": exact["lots"][key] - held,
        "exact_submission": exact_order[0], "exact_limit": exact_order[1],
        "nearest_target_lots": nearest["lots"][key], "nearest_raw_signed": nearest["lots"][key] - held,
        "nearest_submission": nearest_order[0], "nearest_limit": nearest_order[1],
    })
    return row


def position_stability(day_rows):
    by_key = {}
    for row in day_rows:
        by_key.setdefault(row["security_id"], []).append(row)
    result = []
    for key, rows in sorted(by_key.items()):
        require(len(rows) == 4, "A represented position must have four rows")
        certified = [row for row in rows if row["status"] == "CERTIFIED"]
        lots = sorted({row["exact_target_lots"] for row in certified})
        orders = sorted({row["exact_submission"] for row in certified})
        outcome = "stable" if len(lots) == 1 else "input_dependent"
        if len(certified) != 4:
            outcome = "UNKNOWN"
        result.append({
            "signal": rows[0]["signal"], "security_id": key, "ticker": rows[0]["ticker"],
            "held": rows[0]["held"], "certified_combinations": len(certified),
            "exact_target_lots_seen": "|".join(map(str, lots)),
            "exact_submitted_quantities_seen": "|".join(map(str, orders)),
            "exact_target_lot_status": outcome,
            "holding_classifications_seen": "|".join(sorted({row["classification"] for row in certified})),
        })
    return result


def compare_january(proofs, hq_answer, tickers):
    if any(proof["status"] != "CERTIFIED" for proof in proofs.values()):
        return "UNKNOWN"
    for combo, proof in proofs.items():
        interpolation, rep = combo.split("/")
        expected = hq_answer["KKT"][interpolation][rep]
        require(float(proof["risk_multiplier"]) == expected["lambda"] and
                float(proof["half_width"]) == expected["band_half_width"] and
                float(proof["gross_min"]) == expected["min_gross"] and
                proof["positive_covariance_pivots"] == expected["positive_pivots"],
                "January certificate differs from HQ")
        holds = {tickers[key]: float(item["hold_slack"]) for key, item in proof["positions"].items()
                 if item["classification"] in ("hold_interior", "hold_boundary")}
        require(holds == expected["hold_slack"], "January hold margins differ from HQ")
    return "all_four_match"


def evaluate(cases, source_rule, inputs, near, hq_answer):
    require(len(cases) == inputs["max_states"] == 12 and len({c["day"] for c in cases}) == 12 and
            [min(c["day"] for c in cases), max(c["day"] for c in cases)] == inputs["support"],
            "Unexpected fixed-state support")
    certs, dates, result, positions, stable = {}, [], [], [], []
    observed_near, january_comparison = {}, None
    tolerance = F(inputs["candidate_tolerance"])
    for case in sorted(cases, key=lambda x: (x["day"] != JANUARY, x["day"])):
        check_state(case)
        day = case["day"]
        names = case["universe"]
        archive_lots, original, original_cost, archive_scale = source_packet(case, case["targets"], source_rule)
        require(original == case["submitted"], f"{day}: saved standard package disagrees with source rules")
        archive = by_name(original)
        observed_near.update(count_source_near(case, archive))
        face = candidate(case, tolerance)
        proofs, day_rows = {}, []
        for interpolation in INTERPOLATIONS:
            law = moments(case["matrices"][interpolation], names)
            pivots = covariance_pivots(law[2])
            for rep in REPRESENTATIONS:
                label = f"{interpolation}/{rep}"
                if day == JANUARY and not january_matches(case, face):
                    proof = {"status": "UNKNOWN", "errors": [{"check": "january_hq_face_mismatch"}]}
                else:
                    proof = certify(names, case["current_weights"][rep], face, law, pivots)
                proofs[label] = proof
                converted = cuts(case, proof, source_rule) if proof["status"] == "CERTIFIED" else None
                classes = Counter(r["classification"] for r in proof.get("positions", {}).values()) if converted else {}
                result.append({
                    "signal": day, "interpolation": interpolation, "current_representation": rep,
                    "status": proof["status"], "failure_checks": "|".join(sorted({x["check"] for x in proof["errors"]})),
                    "risky_face": face.risky_active, "exact_system_dimension": proof.get("system_dimension"),
                    "positive_covariance_pivots": proof.get("positive_covariance_pivots"),
                    "hold_interior": classes.get("hold_interior", 0), "hold_boundary": classes.get("hold_boundary", 0),
                    "buy": classes.get("buy", 0), "sell": classes.get("sell", 0), "zero": classes.get("zero", 0),
                    "exit": classes.get("exit", 0),
                    "minimum_gross": float(proof["gross_min"]) if "gross_min" in proof else None,
                    "capital_after_fee": float(proof["capital"]) if "capital" in proof else None,
                    "exit_turnover": float(proof["exit_turnover"]) if "exit_turnover" in proof else None,
                    "archived_buy_reserve": original_cost, "archived_buy_scale": archive_scale,
                    "exact_buy_reserve": converted["exact"]["reserve"] if converted else None,
                    "nearest_buy_reserve": converted["nearest"]["reserve"] if converted else None,
                    "exact_differing_submitted_rows": changed_rows(archive, converted["exact"]["packet"]) if converted else None,
                    "nearest_differing_submitted_rows": changed_rows(archive, converted["nearest"]["packet"]) if converted else None,
                })
                day_rows.extend(position_row(case, interpolation, rep, k, proof, converted, archive_lots, archive)
                                for k in sorted(case["targets"]))
        if day == JANUARY:
            january_comparison = compare_january(proofs, hq_answer, case["tickers"])
        certs[day] = {
            "fixed_archive_face": face.labels, "archive_risky_face_active": face.risky_active,
            "archive_capital_from_exact_current": face.archive_capital, "face_conflicts": face.conflicts,
            "nav": case["nav"], "cash": case["cash"], "unsettled": case["unsettled"],
            "receivables": case["receivables"], "marked_equity": case["marked_equity"],
            "matrix_evidence": {k: v for k, v in case["input_checks"].items() if k != "native"},
            "combinations": proofs,
        }
        stability = position_stability(day_rows)
        count = Counter(row["exact_target_lot_status"] for row in stability)
        dates.append({
            "signal": day, "prior_fills": case["prefix_fill_count"], "held": len(case["held"]),
            "outgoing": len(case["held"].keys() - set(names)), "book_submitted_rows": len(original),
            "nav_usd": case["nav"], "settled_cash_usd": case["cash"],
            "unsettled_sales_usd": case["unsettled"], "receivables_usd": case["receivables"],
            "equity_usd": case["marked_equity"], "archive_buy_reserve_usd": original_cost,
            "certified_combinations": sum(p["status"] == "CERTIFIED" for p in proofs.values()),
            "lots_stable_all_four": count["stable"], "lots_input_dependent": count["input_dependent"],
            "lots_unknown": count["UNKNOWN"],
        })
        positions.extend(day_rows)
        stable.extend(stability)
    require(len(result) == inputs["max_combinations"] == 48, "Unexpected number of representations")
    require(observed_near == near and len(near) == 25, "R15 Markowitz near-holdings differ")
    near_rows = [r for r in positions if (r["signal"], r["security_id"]) in near]
    require(len(near_rows) == 100, "Missing representation in R15 subset")
    margins = [(v["hold_slack"], day, combo, key)
               for day, state in certs.items() for combo, p in state["combinations"].items() if p["status"] == "CERTIFIED"
               for key, v in p["positions"].items() if v["classification"] == "hold_interior"]
    smallest = min(margins) if margins else None
    metadata = {
        "cases": dict(Counter(r["status"] for r in result)),
        "position_stability": dict(Counter(r["exact_target_lot_status"] for r in stable)),
        "january_hq": january_comparison, "r15_near_holdings": len(near),
        "smallest_positive_hold_margin": {
            "exact_slack": smallest[0], "approx_slack": float(smallest[0]),
            "signal": smallest[1], "interpolation_and_representation": smallest[2], "security_id": smallest[3],
        } if smallest else None,
    }
    return {
        "states.csv": csv_bytes(sorted(dates, key=lambda r: r["signal"])),
        "cases.csv": csv_bytes(result), "lots.csv": csv_bytes(positions),
        "r15_near.csv": csv_bytes(near_rows), "stability.csv": csv_bytes(stable),
        "certificates.json": encode(certs),
    }, metadata


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Checkout containing HQ and pinned BASE inputs")
    parser.add_argument("--out", type=Path, default=HERE / "results")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--check-native", action="store_true", help="Also compare the first two matrices to native NumPy")
    args = parser.parse_args()
    require(__debug__, "Run with checks enabled")
    root = args.root.resolve()
    manifest = HERE / "inputs.json"
    inputs = read(manifest)
    check_pins(root, inputs)
    source_rule = load_source_rule(root)
    cases = load(root, check_native=args.check_native)
    with localcontext(CTX):
        rows, metadata = evaluate(cases, source_rule, inputs, hq_near(root), read(root / HQ_PROOF))
    rows["receipt.json"] = encode({
        "base": inputs["base"], "start": inputs["hq"], "manifest_sha256": digest(manifest),
        "states": len(cases), "combinations": inputs["max_combinations"], **metadata,
        "solver_calls": 0, "execution_calls": 0,
        "output_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in rows.items()},
    })
    if args.check_native:
        rows["native.json"] = encode({c["day"]: c["input_checks"]["native"] for c in cases
                                      if "native" in c["input_checks"]})
    for name, data in rows.items():
        path = args.out / name
        if args.check:
            require(path.read_bytes() == data, f"Changed result: {name}")
        else:
            with path.open("xb") as file:
                file.write(data)
    print(f'{len(cases)} states / {inputs["max_combinations"]} combinations, {metadata["cases"]}')
    print(f'January HQ {metadata["january_hq"]}; R15 near-holdings {metadata["r15_near_holdings"]}/25')
    print(f'All four exact quantity classifications: {metadata["position_stability"]}')
    print("Solver calls 0; execution calls 0")


if __name__ == "__main__":
    run()
