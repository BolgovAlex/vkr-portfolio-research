#!/usr/bin/env python3
"""R37 Terra A - условные границы номинала первой цены"""

import csv
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import loader
import notional

BOUND_FIELDS = ("model", "signal", "scenario", "criterion", "positions", "r36_min_total_k", "r36_individual_sum_k",
                "min_pass_status", "min_pass_D_cents", "min_pass_k_sum", "max_violation_status", "max_violation_D_cents", "max_violation_k_sum",
                "next_D_status", "next_D_cents", "next_D_k_sum", "guarantee_status", "guarantee_from_D_cents",
                "depth_condition", "full_execution_status", "actual_first_price", "actual_depth", "actual_execution",
                "actual_slippage", "scope", "authorization")
VECTOR_FIELDS = ("model", "signal", "scenario", "criterion", "point", "security_id", "symbol", "quantity", "mark_cents",
                 "limit_cents", "assumed_first_price_cents", "first_shares", "personal_loss_bps", "personal_pass",
                 "D_cents", "quantity_sum", "book_loss_bps", "book_pass", "all_personal_pass", "depth_condition",
                 "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope", "authorization")
CASE_FIELDS = ("case", "criterion", "min_pass_status", "min_pass_D_cents", "max_violation_status", "max_violation_D_cents",
               "next_D_status", "next_D_cents", "guarantee_status", "assumed_depths", "coverage_status", "full_execution_status",
               "actual_execution", "scope", "authorization")
ISSUE_FIELDS = ("path", "model", "signal", "security_id", "status", "action", "reason")


def require(condition, reason, *, key=None, action="verify_result"):
    if not condition:
        raise loader.Stop(reason, key=key, action=action)


def write_csv(path, rows, fields):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_bytes(out.getvalue().encode("utf-8"))


def arithmetic(positions, allocation):
    """Независимо пересчитать все компоненты свидетеля в целых центах"""
    require(set(allocation) == {p["security_id"] for p in positions}, "witness key coverage differs")
    mark = sum(p["Q"] * p["S"] for p in positions)
    require(mark > 0, "book signal denominator is not positive")
    gross, notional_cents, quantity_sum = 0, 0, 0
    personal = {}
    for pos in positions:
        identity, q, s, limit, price = pos["security_id"], pos["Q"], pos["S"], pos["L"], pos["P"]
        k = allocation[identity]
        require(isinstance(k, int) and not isinstance(k, bool) and 0 <= k <= q, "invalid witness quantity")
        individual_gross = k * price + (q - k) * limit
        gross += individual_gross
        notional_cents += k * s
        quantity_sum += k
        personal[identity] = Fraction(10000 * q * s - 9997 * individual_gross, q * s)
    book_loss = Fraction(10000 * mark - 9997 * gross, mark)
    return {"D_cents": notional_cents, "quantity_sum": quantity_sum, "book_loss_bps": book_loss,
            "personal_loss_bps": personal, "book_pass": book_loss <= 10,
            "personal_pass": all(loss <= 10 for loss in personal.values())}


def check_point(positions, point, criterion, expected_pass):
    require(point["status"] == "FOUND" and isinstance(point["allocation"], dict), "missing bound witness")
    check = arithmetic(positions, point["allocation"])
    for field in ("D_cents", "quantity_sum", "book_loss_bps", "personal_loss_bps", "book_pass", "personal_pass"):
        require(check[field] == point[field], "bound witness arithmetic differs")
    require(check["book_pass" if criterion == "BOOK" else "personal_pass"] == expected_pass,
            "bound witness criterion differs")
    return check


def verify_result(positions, result, reference):
    individual = reference["solution"]["individual_minima"]
    require(result["personal_minima"] == individual, "R35 individual minima differ", action="verify_r35")
    counts = result["book_pass_counts"]
    source = reference["source"]
    require(counts["reference_k"] == reference["solution"]["min_total_k"] and
            counts["all"] == int(source["feasible_vectors"]) and
            counts["at_reference_k"] == int(source["boundary_vectors"]),
            "R36 feasible vector counts differ", action="verify_r36")
    for criterion in ("BOOK", "PERSONAL"):
        report = result[criterion]
        passed, failed, following, guarantee = (report[name] for name in ("min_pass", "max_violation", "next_D", "guarantee"))
        if passed["status"] == "FOUND":
            check_point(positions, passed, criterion, True)
        else:
            require(passed["status"] == "NO_PASS" and passed["D_cents"] is None, "invalid no-pass status")
        if failed["status"] == "FOUND":
            check_point(positions, failed, criterion, False)
            if following["status"] == "FOUND":
                check_point(positions, following, criterion, True)
                require(following["D_cents"] > failed["D_cents"] and guarantee["status"] == "FOUND" and
                        guarantee["from_D_cents"] == following["D_cents"], "invalid guarantee threshold")
            else:
                require(following["status"] == "NO_REACHABLE_ABOVE" and following["D_cents"] is None and
                        guarantee["status"] == "NO_REACHABLE_GUARANTEE" and guarantee["from_D_cents"] is None,
                        "invalid unreachable guarantee")
        else:
            require(failed["status"] == "NO_VIOLATION" and failed["D_cents"] is None and
                    following["status"] == "NO_VIOLATION" and following["D_cents"] is None and
                    guarantee["status"] == "ALL_D_PASS" and guarantee["from_D_cents"] == 0,
                    "invalid all-pass guarantee")
        require(guarantee["depth_condition"] == "CONDITIONAL_ON_Q_PER_SECURITY" and
                guarantee["actual_execution"] == "UNKNOWN", "guarantee promoted to actual execution")


def value(number):
    return "NOT_APPLICABLE" if number is None else number


def vector_rows(model, scenario, criterion, label, positions, point):
    if point["status"] != "FOUND":
        return []
    check = arithmetic(positions, point["allocation"])
    rows = []
    for pos in positions:
        identity = pos["security_id"]
        rows.append({"model": model, "signal": "2020-02-28", "scenario": scenario, "criterion": criterion, "point": label,
                     "security_id": identity, "symbol": pos["symbol"], "quantity": pos["Q"], "mark_cents": pos["S"],
                     "limit_cents": pos["L"], "assumed_first_price_cents": pos["P"], "first_shares": point["allocation"][identity],
                     "personal_loss_bps": check["personal_loss_bps"][identity],
                     "personal_pass": "YES" if check["personal_loss_bps"][identity] <= 10 else "NO",
                     "D_cents": check["D_cents"], "quantity_sum": check["quantity_sum"], "book_loss_bps": check["book_loss_bps"],
                     "book_pass": "YES" if check["book_pass"] else "NO", "all_personal_pass": "YES" if check["personal_pass"] else "NO",
                     "depth_condition": "Q_PER_SECURITY_TO_LIMIT", "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN",
                     "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN", "scope": "TEST_ONLY", "authorization": "NOT_GRANTED"})
    return rows


def build_tables(items, references, r35):
    bounds, vectors, hidden = [], [], []
    for model in ("H", "B", "M"):
        source = [item for item in items if item["model"] == model]
        require(source, "missing book", key={"model": model}, action="notional")
        for scenario, delta in (("AT", 0), ("BELOW", -1), ("ABOVE", 1)):
            positions = [{**item, "P": item["S"] + delta} for item in source]
            reference = references[(model, scenario)]
            result = notional.analyze(positions, r35, reference_k=reference["solution"]["min_total_k"])
            verify_result(positions, result, reference)
            for criterion in ("BOOK", "PERSONAL"):
                report = result[criterion]
                first, last, next_point, guarantee = (report[name] for name in ("min_pass", "max_violation", "next_D", "guarantee"))
                bounds.append({"model": model, "signal": "2020-02-28", "scenario": scenario, "criterion": criterion,
                               "positions": len(positions), "r36_min_total_k": reference["solution"]["min_total_k"],
                               "r36_individual_sum_k": reference["solution"]["individual_sum"],
                               "min_pass_status": first["status"], "min_pass_D_cents": value(first["D_cents"]),
                               "min_pass_k_sum": value(first.get("quantity_sum")),
                               "max_violation_status": last["status"], "max_violation_D_cents": value(last["D_cents"]),
                               "max_violation_k_sum": value(last.get("quantity_sum")),
                               "next_D_status": next_point["status"], "next_D_cents": value(next_point["D_cents"]),
                               "next_D_k_sum": value(next_point.get("quantity_sum")),
                               "guarantee_status": guarantee["status"], "guarantee_from_D_cents": value(guarantee["from_D_cents"]),
                               "depth_condition": guarantee["depth_condition"], "full_execution_status": "UNKNOWN",
                               "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN",
                               "actual_slippage": "UNKNOWN", "scope": "TEST_ONLY", "authorization": "NOT_GRANTED"})
                for label, point in (("MIN_PASS", first), ("MAX_VIOLATION", last), ("NEXT_D", next_point)):
                    vectors.extend(vector_rows(model, scenario, criterion, label, positions, point))
            if model == "B" and scenario == "ABOVE":
                witness = reference["solution"]["max_witness"]
                data = arithmetic(positions, witness["allocation"])
                require(data["book_pass"] and not data["personal_pass"] and len(witness["violations"]) == 2,
                        "R36 hidden personal losses witness differs", action="verify_r36")
                point = {"status": "FOUND", "allocation": witness["allocation"]}
                hidden.extend(vector_rows(model, scenario, "BOOK_WITH_PERSONAL_VIOLATION", "R36_MAX_VIOLATIONS", positions, point))
    require(len(bounds) == 18 and hidden, "bound or hidden example coverage differs")
    return bounds, vectors, hidden


def synthetic_cases(r35, r36):
    same = [{"security_id": "TEST.A", "Q": 1, "S": 10000, "L": 9980, "P": 10000},
            {"security_id": "TEST.B", "Q": 1, "S": 10000, "L": 9999, "P": 10000}]
    equal = [{"security_id": "TEST.EQUAL", "Q": 1, "S": 9997, "L": 9990, "P": 9990}]
    impossible = [{"security_id": "TEST.NO_PASS", "Q": 1, "S": 10000, "L": 9980, "P": 9990}]
    cases = []
    for label, positions in (("SAME_D_DIFFERENT_RESULT", same), ("EXACT_10_BPS_ALL_PASS", equal), ("NO_PASS", impossible)):
        result = notional.analyze(positions, r35)
        for criterion in ("BOOK", "PERSONAL"):
            report = result[criterion]
            first, last, following, guarantee = (report[name] for name in ("min_pass", "max_violation", "next_D", "guarantee"))
            cases.append({"case": label, "criterion": criterion, "min_pass_status": first["status"],
                          "min_pass_D_cents": value(first["D_cents"]), "max_violation_status": last["status"],
                          "max_violation_D_cents": value(last["D_cents"]), "next_D_status": following["status"],
                          "next_D_cents": value(following["D_cents"]), "guarantee_status": guarantee["status"],
                          "assumed_depths": "Q_PER_SECURITY", "coverage_status": "CONDITIONAL", "full_execution_status": "UNKNOWN",
                          "actual_execution": "UNKNOWN", "scope": "SYNTHETIC_TEST_ONLY", "authorization": "NOT_GRANTED"})
    book_same = next(x for x in cases if x["case"] == "SAME_D_DIFFERENT_RESULT" and x["criterion"] == "BOOK")
    require((book_same["min_pass_D_cents"], book_same["max_violation_D_cents"], book_same["next_D_cents"]) == (10000, 10000, 20000),
            "same-notional synthetic case differs")
    usd = [{"security_id": p["security_id"], "Q": p["Q"], "S": Fraction(p["S"], 100),
            "L": Fraction(p["L"], 100), "P": Fraction(p["P"], 100)} for p in same]
    for label, depths in (("SHORT_ONE_SHARE", {"TEST.A": 0, "TEST.B": 1}),
                          ("UNKNOWN_DEPTH", {"TEST.A": None, "TEST.B": 1})):
        coverage = r36.assess_coverage(usd, depths, r35)
        wanted = "NOT_PROVEN" if label == "SHORT_ONE_SHARE" else "UNKNOWN"
        require(coverage["status"] == wanted and coverage["actual_execution"] == "UNKNOWN", "synthetic coverage differs")
        cases.append({"case": label, "criterion": "BOOK", "min_pass_status": "NOT_APPLICABLE", "min_pass_D_cents": "NOT_APPLICABLE",
                      "max_violation_status": "NOT_APPLICABLE", "max_violation_D_cents": "NOT_APPLICABLE",
                      "next_D_status": "NOT_APPLICABLE", "next_D_cents": "NOT_APPLICABLE", "guarantee_status": "NOT_APPLICABLE",
                      "assumed_depths": "TEST.A:" + ("UNKNOWN" if depths["TEST.A"] is None else str(depths["TEST.A"])) + ";TEST.B:1",
                      "coverage_status": wanted, "full_execution_status": wanted, "actual_execution": "UNKNOWN",
                      "scope": "SYNTHETIC_TEST_ONLY", "authorization": "NOT_GRANTED"})
    return cases


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    hashes = None
    try:
        items, references, r35, r36, hashes = loader.read_inputs(root)
        bounds, vectors, hidden = build_tables(items, references, r35)
        cases = synthetic_cases(r35, r36)
        write_csv(output / "boundaries.csv", bounds, BOUND_FIELDS)
        write_csv(output / "vectors.csv", vectors, VECTOR_FIELDS)
        write_csv(output / "hidden.csv", hidden, VECTOR_FIELDS)
        write_csv(output / "cases.csv", cases, CASE_FIELDS)
        write_csv(output / "issues.csv", [], ISSUE_FIELDS)
        report = {"role": "terra_a", "code_status": "PASS", "input_data_files": 3, "prior_code_files": 2,
                  "positions": len(items), "boundaries": len(bounds), "vector_rows": len(vectors), "hidden_rows": len(hidden),
                  "commission_bps": 3, "signal_loss_cap_bps": 10,
                  "account_transition": "STOP_FE_UNPROVED_DUE_PAYMENT", "last_accepted_close": "2020-02-28",
                  "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN",
                  "full_execution_guarantee": "UNKNOWN", "scope": "TEST_ONLY", "authorization": "NOT_GRANTED", "schedule_slots": 72,
                  "r34_prior_price_exposure": True,
                  "limitations": ["notional thresholds require sufficient depth separately for each security",
                                  "D is a diagnostic counter, not transferable liquidity", "no optimizer search, trades, march account or annual path",
                                  "the R34 historical sequence violation remains"]}
        (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except Exception as error:
        key = getattr(error, "key", {})
        issue = {name: key.get(name, "") for name in ("path", "model", "signal", "security_id")}
        issue.update(status="STOP", action=getattr(error, "action", "role_build"), reason=getattr(error, "reason", str(error)))
        write_csv(output / "issues.csv", [issue], ISSUE_FIELDS)
        report = {"role": "terra_a", "code_status": "STOP", "reason": issue["reason"],
                  "account_transition": "STOP_FE_UNPROVED_DUE_PAYMENT", "last_accepted_close": "2020-02-28",
                  "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN",
                  "actual_slippage": "UNKNOWN", "full_execution_guarantee": "UNKNOWN", "authorization": "NOT_GRANTED"}
        (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        raise
    finally:
        if hashes is not None:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": digest} for path, digest in sorted(hashes.items())],
                      ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
