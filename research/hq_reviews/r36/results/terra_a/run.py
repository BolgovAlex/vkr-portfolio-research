#!/usr/bin/env python3
"""R36 Terra A - условные ограничения по книге и отдельным выпускам"""

import csv
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aggregate
import loader

COMPARISON_FIELDS = ("model", "signal", "scenario", "positions", "book_mark_usd", "status", "min_total_k",
                     "sum_individual_min_k", "counter_difference", "min_violations", "max_violations",
                     "loss_min_violations_bps", "loss_max_violations_bps", "best_one_less_loss_bps",
                     "depth_assumption", "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope", "authorization")
VECTOR_FIELDS = ("model", "signal", "scenario", "witness", "security_id", "symbol", "quantity", "mark_usd",
                 "limit_usd", "assumed_first_price_usd", "individual_min_k", "first_shares", "personal_loss_bps",
                 "personal_exceeds_10_bps", "total_first_shares", "book_loss_bps", "book_threshold_status",
                 "depth_assumption", "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope", "authorization")
CASE_FIELDS = ("case", "quantities", "assumed_depths", "min_total_k", "min_violations", "max_violations", "book_loss_bps", "coverage_status",
               "full_exit_status", "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope", "authorization")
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


def arithmetic(positions, allocation, r35):
    """Пересчитать свидетель по полному ключу без округления"""
    require(set(allocation) == {p["security_id"] for p in positions}, "witness key coverage differs")
    mark = sum((p["Q"] * p["S"] for p in positions), Fraction(0))
    gross, losses, violations = Fraction(0), {}, []
    for pos in positions:
        identity = pos["security_id"]
        k = allocation[identity]
        require(isinstance(k, int) and not isinstance(k, bool) and 0 <= k <= pos["Q"], "invalid witness quantity")
        gross += k * pos["P"] + (pos["Q"] - k) * pos["L"]
        loss = 10000 * r35.loss(pos["Q"], pos["S"], pos["L"], k, pos["P"])
        losses[identity] = loss
        if loss > 10:
            violations.append(identity)
    net = Fraction(9997, 10000) * gross
    return {"total_k": sum(allocation.values()), "mark": mark, "net": net,
            "loss_bps": 10000 * (mark - net) / mark, "losses": losses, "violations": sorted(violations)}


def best_with_count(positions, count, r35):
    """Максимум выручки при данном счетчике как независимая проверка"""
    allocation = {p["security_id"]: 0 for p in positions}
    remaining = count
    for pos in sorted(positions, key=lambda x: (-(x["P"] - x["L"]), x["security_id"])):
        take = min(remaining, pos["Q"])
        allocation[pos["security_id"]] = take
        remaining -= take
    require(remaining == 0, "counter exceeds book size")
    return arithmetic(positions, allocation, r35)


def check_witness(positions, witness, total, passing, r35):
    require(isinstance(witness, dict), "missing witness")
    exact = arithmetic(positions, witness["allocation"], r35)
    require(exact["total_k"] == total and exact["net"] == witness["net_proceeds"] and
            exact["loss_bps"] == witness["loss_bps"] and exact["violations"] == sorted(witness["violations"]) and
            ((exact["loss_bps"] <= 10) if passing else (exact["loss_bps"] > 10)),
            "witness arithmetic differs")
    return exact


def verify_solution(positions, result, r35):
    require(result["status"] == "PASS", "aggregate threshold is impossible", action="aggregate")
    k = result["min_total_k"]
    require(isinstance(k, int) and not isinstance(k, bool) and 0 <= k <= sum(p["Q"] for p in positions),
            "invalid minimum counter")
    minimum = check_witness(positions, result["min_witness"], k, True, r35)
    maximum = check_witness(positions, result["max_witness"], k, True, r35)
    require(len(minimum["violations"]) == result["min_violations"] and
            len(maximum["violations"]) == result["max_violations"] and
            0 <= result["min_violations"] <= result["max_violations"] <= len(positions),
            "violation count differs")
    require(minimum["mark"] == result["book_mark"] and result["target_proceeds"] == Fraction(999, 1000) * minimum["mark"],
            "book threshold differs")
    individual = result["individual_minima"]
    require(set(individual) == {p["security_id"] for p in positions} and
            all(individual[p["security_id"]] == p["expected_min"] for p in positions),
            "saved individual minima differ", action="verify_r35")
    individual_sum = sum(individual.values())
    require(result["individual_sum"] == individual_sum and k <= individual_sum,
            "individual comparison differs", action="verify_r35")
    if k:
        previous = check_witness(positions, result["previous_witness"], k - 1, False, r35)
        best = best_with_count(positions, k - 1, r35)
        require(previous["net"] == best["net"], "one-less witness is not maximum proceeds")
    else:
        require(result["previous_witness"] == "NOT_APPLICABLE", "unexpected one-less witness")
    return minimum, maximum


def vector_rows(model, scenario, label, positions, allocation, minima, r35):
    check = arithmetic(positions, allocation, r35)
    output = []
    for p in positions:
        identity = p["security_id"]
        output.append({"model": model, "signal": "2020-02-28", "scenario": scenario, "witness": label,
                       "security_id": identity, "symbol": p["symbol"], "quantity": p["Q"], "mark_usd": p["S"],
                       "limit_usd": p["L"], "assumed_first_price_usd": p["P"], "individual_min_k": minima[identity],
                       "first_shares": allocation[identity], "personal_loss_bps": check["losses"][identity],
                       "personal_exceeds_10_bps": "YES" if identity in check["violations"] else "NO",
                       "total_first_shares": check["total_k"], "book_loss_bps": check["loss_bps"],
                       "book_threshold_status": "WITHIN_10_BPS" if check["loss_bps"] <= 10 else "ABOVE_10_BPS",
                       "depth_assumption": "EACH_SECURITY_Q_TO_LIMIT", "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN",
                       "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN", "scope": "TEST_ONLY", "authorization": "NOT_GRANTED"})
    return output


def build_tables(items, r35):
    comparisons, vectors = [], []
    for model in ("H", "B", "M"):
        source = [item for item in items if item["model"] == model]
        require(source, "missing book", key={"model": model}, action="aggregate")
        for scenario, delta in (("AT", Fraction(0)), ("BELOW", Fraction(-1, 100)), ("ABOVE", Fraction(1, 100))):
            positions = [{**item, "P": item["S"] + delta, "expected_min": item["needs"][scenario]} for item in source]
            result = aggregate.solve(positions, r35)
            min_w, max_w = verify_solution(positions, result, r35)
            k = result["min_total_k"]
            previous = result["previous_witness"]
            comparisons.append({"model": model, "signal": "2020-02-28", "scenario": scenario,
                                "positions": len(positions), "book_mark_usd": result["book_mark"], "status": result["status"],
                                "min_total_k": k, "sum_individual_min_k": result["individual_sum"],
                                "counter_difference": result["individual_sum"] - k,
                                "min_violations": result["min_violations"], "max_violations": result["max_violations"],
                                "loss_min_violations_bps": min_w["loss_bps"], "loss_max_violations_bps": max_w["loss_bps"],
                                "best_one_less_loss_bps": previous["loss_bps"] if k else "NOT_APPLICABLE",
                                "depth_assumption": "EACH_SECURITY_Q_TO_LIMIT", "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN",
                                "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN", "scope": "TEST_ONLY", "authorization": "NOT_GRANTED"})
            for label, allocation in (("MIN_VIOLATIONS", result["min_witness"]["allocation"]),
                                      ("MAX_VIOLATIONS", result["max_witness"]["allocation"]),
                                      ("INDIVIDUAL_MINIMA", result["individual_minima"])):
                vectors.extend(vector_rows(model, scenario, label, positions, allocation, result["individual_minima"], r35))
            if k:
                vectors.extend(vector_rows(model, scenario, "ONE_LESS", positions, previous["allocation"], result["individual_minima"], r35))
    require(len(comparisons) == 9, "expected nine comparisons")
    return comparisons, vectors


def synthetic_cases(r35):
    equal = [{"security_id": "TEST.EQUAL", "Q": 1, "S": Fraction(9997, 100),
              "L": Fraction(9990, 100), "P": Fraction(9997, 100)}]
    result = aggregate.solve(equal, r35)
    require(result["status"] == "PASS" and result["min_total_k"] == 0 and
            result["min_witness"]["loss_bps"] == 10 and result["max_violations"] == 0,
            "exact-threshold synthetic case failed")
    equal_coverage = aggregate.assess_coverage(equal, {"TEST.EQUAL": 1}, r35)
    require(equal_coverage["status"] == "CONDITIONAL" and equal_coverage["actual_execution"] == "UNKNOWN",
            "exact-threshold coverage differs")
    cases = [{"case": "EXACT_10_BPS", "quantities": "TEST.EQUAL:1", "assumed_depths": "TEST.EQUAL:1",
              "min_total_k": 0, "min_violations": 0, "max_violations": 0,
              "book_loss_bps": result["min_witness"]["loss_bps"], "coverage_status": equal_coverage["status"],
              "full_exit_status": "CONDITIONAL_WITHIN_10_BPS", "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN",
              "actual_execution": equal_coverage["actual_execution"], "actual_slippage": "UNKNOWN",
              "scope": "SYNTHETIC_TEST_ONLY", "authorization": "NOT_GRANTED"}]
    split = [{"security_id": "TEST.A", "Q": 2, "S": Fraction(9997, 100), "L": Fraction(9989, 100), "P": Fraction(9997, 100)},
             {"security_id": "TEST.B", "Q": 1, "S": Fraction(9997, 100), "L": Fraction(9991, 100), "P": Fraction(9997, 100)}]
    result = aggregate.solve(split, r35)
    require(result["status"] == "PASS" and result["min_total_k"] == 1 and
            result["min_violations"] == 0 and result["max_violations"] == 1,
            "different violation extrema synthetic case failed")
    for name, depths in (("SHORT_ONE_SHARE", {"TEST.A": 1, "TEST.B": 1}),
                         ("UNKNOWN_DEPTH", {"TEST.A": None, "TEST.B": 1}),
                         ("FULL_DEPTH_CONDITIONAL", {"TEST.A": 2, "TEST.B": 1})):
        coverage = aggregate.assess_coverage(split, depths, r35)
        status = coverage["status"]
        assumed = ";".join(identity + ":" + ("UNKNOWN" if depths[identity] is None else str(depths[identity])) for identity in sorted(depths))
        cases.append({"case": name, "quantities": "TEST.A:2;TEST.B:1", "assumed_depths": assumed,
                      "min_total_k": result["min_total_k"], "min_violations": result["min_violations"],
                      "max_violations": result["max_violations"], "book_loss_bps": result["min_witness"]["loss_bps"],
                      "coverage_status": status, "full_exit_status": "CONDITIONAL_WITHIN_10_BPS" if status == "CONDITIONAL" else status,
                      "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": coverage["actual_execution"],
                      "actual_slippage": "UNKNOWN", "scope": "SYNTHETIC_TEST_ONLY", "authorization": "NOT_GRANTED"})
    require([row["coverage_status"] for row in cases[1:]] == ["NOT_PROVEN", "UNKNOWN", "CONDITIONAL"],
            "coverage synthetic cases failed")
    return cases


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    hashes = None
    try:
        items, r35, hashes = loader.read_inputs(root)
        comparisons, vectors = build_tables(items, r35)
        cases = synthetic_cases(r35)
        write_csv(output / "comparison.csv", comparisons, COMPARISON_FIELDS)
        write_csv(output / "vectors.csv", vectors, VECTOR_FIELDS)
        write_csv(output / "cases.csv", cases, CASE_FIELDS)
        write_csv(output / "issues.csv", [], ISSUE_FIELDS)
        report = {"role": "terra_a", "code_status": "PASS", "input_data_files": 2, "r35_code_files": 1,
                  "positions": len(items), "comparisons": len(comparisons), "vector_rows": len(vectors),
                  "commission_bps": 3, "signal_loss_cap_bps": 10,
                  "account_transition": "STOP_FE_UNPROVED_DUE_PAYMENT", "last_accepted_close": "2020-02-28",
                  "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN",
                  "scope": "TEST_ONLY", "authorization": "NOT_GRANTED", "schedule_slots": 72,
                  "r34_prior_price_exposure": True,
                  "limitations": ["full-order condition requires sufficient depth separately for each security",
                                  "counter K is not shared or observed liquidity", "no optimizer search, trades, march account or annual path",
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
                  "actual_slippage": "UNKNOWN", "authorization": "NOT_GRANTED"}
        (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        raise
    finally:
        if hashes is not None:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": value} for path, value in sorted(hashes.items())],
                      ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
