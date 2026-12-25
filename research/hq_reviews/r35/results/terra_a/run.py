#!/usr/bin/env python3
"""R35 Terra A - границы условных потерь от отметки сигнала"""

import csv
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import frontier
import loader

BASE_FIELDS = loader.FIELDS
FRONTIER_FIELDS = BASE_FIELDS + (
    "first_shares", "status", "min_first_price_usd", "loss_at_min_price_bps", "min_first_price_cents",
    "loss_at_min_cent_bps", "previous_cent", "previous_cent_status", "loss_at_previous_cent_bps",
    "loss_at_limit_for_k_zero_bps", "depth_assumption", "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope",
)
SUMMARY_FIELDS = BASE_FIELDS + (
    "scenario", "assumed_first_price_usd", "status", "reason", "minimum_first_shares",
    "loss_at_min_k_bps", "previous_k", "loss_at_previous_k_bps", "best_k", "loss_at_best_k_bps",
    "depth_assumption", "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope",
)
CASE_FIELDS = ("case", "quantity", "first_shares", "mark_usd", "limit_usd", "first_price_usd",
               "assumed_total_depth", "conditional_full_loss_bps", "coverage_status", "full_order_guarantee_status",
               "actual_first_price", "actual_depth", "actual_execution", "actual_slippage", "scope", "authorization")
ISSUE_FIELDS = ("path", "model", "signal", "security_id", "status", "action", "reason")


def require(condition, reason, *, key=None, action="verify_result"):
    if not condition:
        raise loader.Stop(reason, key=key, action=action)


def csv_bytes(rows, fields):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def write_csv(path, rows, fields):
    path.write_bytes(csv_bytes(rows, fields))


def base(row):
    return {field: row[field] for field in BASE_FIELDS}


def bps(value):
    if isinstance(value, (Fraction, int)) and not isinstance(value, bool):
        return 10000 * value
    return value


def exact_loss_bps(quantity, mark, limit, k, price):
    gross = k * price + (quantity - k) * limit
    return 10000 * (quantity * mark - Fraction(9997, 10000) * gross) / (quantity * mark)


def validate_boundary(quantity, mark, limit, k, result):
    """Независимо проверить цену, потери и соседний цент"""
    if result["status"] == "IMPOSSIBLE":
        require(k == 0 and exact_loss_bps(quantity, mark, limit, 0, limit) > 10,
                "invalid impossible first-price bound")
        return
    require(result["status"] == "PASS", "unknown boundary status")
    p = Fraction(result["min_price"])
    cents = int(result["min_cents"])
    tick = Fraction(cents, 100)
    actual = exact_loss_bps(quantity, mark, limit, k, p)
    tick_loss = exact_loss_bps(quantity, mark, limit, k, tick)
    require(p >= limit and tick >= p and Fraction(cents - 1, 100) < p and
            actual == bps(result["loss_at_min_price"]) and actual <= 10 and
            tick_loss == bps(result["loss_at_min_cent"]) and tick_loss <= 10,
            "first-price boundary or cent witness differs")
    if p > limit:
        require(k > 0 and actual == 10, "continuous boundary is not tight")
    previous = Fraction(cents - 1, 100)
    require(int(result["previous_cent"]) == cents - 1, "previous cent differs")
    if previous < limit:
        require(result["previous_cent_status"] == "BELOW_LIMIT", "previous cent limit status differs")
    else:
        require(result["previous_cent_status"] == "ABOVE_CAP" and
                exact_loss_bps(quantity, mark, limit, k, previous) == bps(result["loss_at_previous_cent"]) and
                exact_loss_bps(quantity, mark, limit, k, previous) > 10, "previous cent loss status differs")


def validate_at_price(quantity, mark, limit, price, result):
    """Проверить минимальность числа по первой цене"""
    if price <= 0 or price < limit:
        require(result["status"] == "BELOW_LIMIT", "invalid price status")
        return
    if result["status"] == "IMPOSSIBLE":
        require(exact_loss_bps(quantity, mark, limit, quantity, price) > 10,
                "impossible status lacks a full-first-price witness")
        return
    require(result["status"] == "PASS", "unknown fixed-price status")
    k = int(result["min_k"])
    loss = exact_loss_bps(quantity, mark, limit, k, price)
    require(0 <= k <= quantity and loss <= 10 and loss == bps(result["loss_at_min_k"]),
            "fixed-price depth boundary differs")
    if k:
        prev = exact_loss_bps(quantity, mark, limit, k - 1, price)
        require(int(result["previous_k"]) == k - 1 and prev > 10 and
                prev == bps(result["loss_at_previous_k"]), "previous depth does not violate threshold")
    else:
        require(result["previous_k"] == "NOT_APPLICABLE", "previous depth exists before zero")


def build_tables(rows):
    curve, summary = [], []
    for item in rows:
        q, s, limit = item["shares"], item["mark_value"], Fraction(item["sell_limit_cents"], 100)
        shared = {**base(item), "depth_assumption": "AT_LEAST_Q_TO_LIMIT_AND_K_AT_FIRST_PRICE",
                  "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN",
                  "actual_slippage": "UNKNOWN", "scope": "TEST_ONLY"}
        for k in range(q + 1):
            result = frontier.boundary(q, s, limit, k)
            validate_boundary(q, s, limit, k, result)
            curve.append({**shared, "first_shares": k, "status": result["status"],
                          "min_first_price_usd": result["min_price"], "loss_at_min_price_bps": bps(result["loss_at_min_price"]),
                          "min_first_price_cents": result["min_cents"], "loss_at_min_cent_bps": bps(result["loss_at_min_cent"]),
                          "previous_cent": result["previous_cent"], "previous_cent_status": result["previous_cent_status"],
                          "loss_at_previous_cent_bps": bps(result["loss_at_previous_cent"]),
                          "loss_at_limit_for_k_zero_bps": exact_loss_bps(q, s, limit, 0, limit) if k == 0 else "NOT_APPLICABLE"})
        for name, price in (("AT_SIGNAL", s), ("ABOVE_SIGNAL_1_CENT", s + Fraction(1, 100)),
                            ("BELOW_SIGNAL_1_CENT", s - Fraction(1, 100))):
            result = frontier.at_price(q, s, limit, price)
            validate_at_price(q, s, limit, price, result)
            summary.append({**shared, "scenario": name, "assumed_first_price_usd": price,
                            "status": result["status"], "reason": result["reason"],
                            "minimum_first_shares": result["min_k"], "loss_at_min_k_bps": bps(result["loss_at_min_k"]),
                            "previous_k": result["previous_k"], "loss_at_previous_k_bps": bps(result["loss_at_previous_k"]),
                            "best_k": result["best_k"], "loss_at_best_k_bps": bps(result["loss_at_best_k"])})
    require(len(curve) == sum(row["shares"] + 1 for row in rows) and len(summary) == 3 * len(rows),
            "incomplete k or signal-price coverage")
    return curve, summary


def synthetic_cases():
    q, s, limit, k = 10, Fraction(100), Fraction(95), 9
    examples = (("short_one_share", Fraction(101), 9), ("unknown_total_depth", Fraction(101), None),
                ("conditional_full_within_cap", Fraction(101), 10), ("conditional_full_above_cap", Fraction(100), 10))
    result = []
    for name, price, depth in examples:
        c = frontier.coverage(q, depth)
        loss = bps(frontier.loss(q, s, limit, k, price))
        state = ("NOT_PROVEN" if c["status"] == "NOT_PROVEN" else "UNKNOWN" if c["status"] == "UNKNOWN" else
                 "CONDITIONAL_WITHIN_10_BPS" if loss <= 10 else "CONDITIONAL_ABOVE_10_BPS")
        result.append({"case": name, "quantity": q, "first_shares": k, "mark_usd": s, "limit_usd": limit,
                       "first_price_usd": price, "assumed_total_depth": "UNKNOWN" if depth is None else depth,
                       "conditional_full_loss_bps": loss, "coverage_status": c["status"],
                       "full_order_guarantee_status": state, "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN",
                       "actual_execution": c["execution_status"], "actual_slippage": "UNKNOWN",
                       "scope": "SYNTHETIC_TEST_ONLY", "authorization": "NOT_GRANTED"})
    return result


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    verified = False
    try:
        rows = loader.read_limits(root)
        verified = True
        curve, summary = build_tables(rows)
        write_csv(output / "frontier.csv", curve, FRONTIER_FIELDS)
        write_csv(output / "summary.csv", summary, SUMMARY_FIELDS)
        write_csv(output / "cases.csv", synthetic_cases(), CASE_FIELDS)
        write_csv(output / "issues.csv", [], ISSUE_FIELDS)
        report = {"role": "terra_a", "code_status": "PASS", "input_data_files": 1,
                  "positions": len(rows), "frontier_rows": len(curve), "summary_rows": len(summary),
                  "commission_bps": 3, "signal_loss_cap_bps": 10,
                  "account_transition": "STOP_FE_UNPROVED_DUE_PAYMENT", "last_accepted_close": "2020-02-28",
                  "actual_first_price": "UNKNOWN", "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN",
                  "scope": "TEST_ONLY", "authorization": "NOT_GRANTED", "schedule_slots": 72,
                  "r34_prior_price_exposure": True,
                  "limitations": ["full-order boundaries require k at first price and total Q to limit",
                                  "no new trades, optimization, account transition or annual path",
                                  "the R34 historical sequence violation remains"]}
        (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except Exception as error:
        key = getattr(error, "key", {})
        issue = {name: key.get(name, "") for name in ("path", "model", "signal", "security_id")}
        issue.update(status="STOP", action=getattr(error, "action", "role_build"), reason=getattr(error, "reason", str(error)))
        write_csv(output / "issues.csv", [issue], ISSUE_FIELDS)
        report = {"role": "terra_a", "code_status": "STOP", "reason": issue["reason"],
                  "account_transition": "STOP_FE_UNPROVED_DUE_PAYMENT", "actual_depth": "UNKNOWN",
                  "actual_first_price": "UNKNOWN", "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN", "authorization": "NOT_GRANTED"}
        (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        raise
    finally:
        if verified:
            write_csv(output / "input_hashes.csv", [{"path": loader.LIMITS, "sha256": loader.LIMITS_SHA}], ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
