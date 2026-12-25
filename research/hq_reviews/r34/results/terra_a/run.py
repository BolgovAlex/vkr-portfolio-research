#!/usr/bin/env python3
"""R34 Terra A - условные границы продажи без движения счетов"""

import csv
import io
import json
import sys
import types
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import calc
import inputs

PLAN = "research/hq_reviews/r25/PLAN.md"
ISSUE_FIELDS = ("security_id", "status", "action", "reason")
EXPECTED_R33_COMMIT = "320da4ff83961ef127863d71df8a939de5025b49"
HISTORICAL_SEQUENCE_STATUS = "FAIL_PRICE_VIEW_BEFORE_FREEZE"


def require(condition, reason, *, path="", action="verify_result"):
    if not condition:
        raise inputs.Stop(reason, path=path, action=action)


def csv_bytes(rows, fields):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def write_csv(path, rows, fields):
    path.write_bytes(csv_bytes(rows, fields))


def stage_limits(locked):
    """Зафиксировать лимиты только по отметкам и сверить с протоколом"""
    locked.read(PLAN)
    source = inputs.csv_rows(locked.read(inputs.EXITS), inputs.EXIT_FIELDS)
    result = calc.freeze_limits(source)
    require(len(result) == 11 and len({row["security_id"] for row in result}) == 4,
            "exit coverage differs", path=inputs.EXITS, action="freeze_limits")
    recorded = locked.read(inputs.FROZEN)
    require(csv_bytes(result, calc.FROZEN_FIELDS) == recorded, "frozen limit table differs",
            path=inputs.FROZEN, action="freeze_limits")
    return result


def pinned_r33(locked):
    path = inputs.R33_DEPTH
    module = types.ModuleType("r34_pinned_r33_terra_a_depth")
    module.__file__ = str(locked.root / path)
    exec(compile(locked.read(path), path, "exec"), module.__dict__)
    return module


def prior_status(locked):
    prior = json.loads(locked.read(inputs.R33_SUMMARY).decode("utf-8"))
    require(prior["source_price_status"] == "UNKNOWN" and prior["source_unknown_prices"] == 43 and
            prior["source_event_stop"] == 14 and prior["schedule_slots"] == 72 and
            prior["schedule_authorization"] == "NOT_GRANTED", "prior source status changed",
            path=inputs.R33_SUMMARY, action="verify_prior")
    versions = json.loads(locked.read(inputs.R34 + "inputs.json").decode("utf-8"))
    require(versions["roles"]["terra_a"]["commit"] == EXPECTED_R33_COMMIT,
            "R33 role revision differs", path=inputs.R34 + "inputs.json", action="verify_prior")
    return prior


def verify_scenarios(frozen, rows):
    """Независимо проверить ключи, направление цены и минимальность глубины"""
    expected = {(row["model"], row["security_id"]): row for row in frozen}
    require(len(rows) == 3 * len(expected), "scenario coverage differs")
    seen = set()
    for row in rows:
        key = (row["model"], row["security_id"])
        point = row["scenario"]
        require(key in expected and point in ("baseline", "last_admissible", "first_inadmissible") and
                (key, point) not in seen, "scenario key duplicated or unexpected")
        seen.add((key, point))
        initial = expected[key]
        require(row["signal"] == initial["signal"] and int(row["shares"]) == initial["shares"] and
                int(row["sell_limit_cents"]) == initial["sell_limit_cents"] and
                row["authorization"] == "NOT_GRANTED" and row["scope"] == "TEST_ONLY" and
                row["observed_depth"] == row["actual_execution"] == row["actual_slippage"] == "UNKNOWN",
                "conditional source, book, or authorization changed")
        if row["first_price_usd"] in (None, "", "UNKNOWN"):
            require(row["required_first_shares"] in (None, "", "UNKNOWN"), "unknown price has a depth bound")
            continue
        p = Fraction(row["first_price_usd"])
        limit = Fraction(initial["sell_limit_cents"], 100)
        require(p > 0, "first price is not positive")
        if p < limit:
            require(row["required_first_shares"] in (None, "", "UNKNOWN"), "below-limit price has a depth bound")
            continue
        floor = 10000 * (p - limit) / p
        last = floor.numerator // floor.denominator
        wanted = {"baseline": 0, "last_admissible": last, "first_inadmissible": last + 1}[point]
        stressed = p * Fraction(10000 - wanted, 10000)
        require(int(row["last_admissible_bps"]) == last and int(row["first_inadmissible_bps"]) == last + 1 and
                int(row["decline_bps"]) == wanted and Fraction(row["scenario_price_usd"]) == stressed,
                "price decline boundary differs")
        if stressed < limit:
            require(row["required_first_shares"] in (None, "", "UNKNOWN") and row["limit_relation"] == "BELOW",
                    "below-limit price has a depth bound")
            continue
        quantity = int(initial["shares"])
        k = int(row["required_first_shares"])
        worst = Fraction(10000 * (quantity - k), quantity) * (stressed - limit) / stressed
        require(0 <= k <= quantity and Fraction(row["worst_bps"]) == worst and worst <= 10,
                "depth bound exceeds cap")
        if k:
            previous = Fraction(10000 * (quantity - k + 1), quantity) * (stressed - limit) / stressed
            require(int(row["previous_first_shares"]) == k - 1 and Fraction(row["previous_worst_bps"]) == previous and
                    previous > 10, "depth bound is not minimal")
        else:
            no_predecessor = (None, "", "NOT_APPLICABLE")
            require(row["previous_first_shares"] in no_predecessor and row["previous_worst_bps"] in no_predecessor,
                    "invalid preceding depth")
    require(len(seen) == len(expected) * 3, "scenario keys missing")


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    locked = None
    try:
        locked = inputs.Locked(root)
        prior = prior_status(locked)
        r33_depth = pinned_r33(locked)
        frozen = stage_limits(locked)
        write_csv(output / "limits.csv", frozen, calc.FROZEN_FIELDS)
        prices, issues = inputs.select_prices(locked.read(inputs.CLOSES), {row["security_id"] for row in frozen})
        rows = calc.scenarios(frozen, prices, r33_depth)
        verify_scenarios(frozen, rows)
        known_issue_keys = {row["security_id"] for row in issues}
        for row in rows:
            if row["price_status"] == "UNKNOWN" and row["security_id"] not in known_issue_keys:
                issues.append({"security_id": row["security_id"], "status": "UNKNOWN", "action": "validate_price",
                               "reason": row["price_reason"]})
                known_issue_keys.add(row["security_id"])
        write_csv(output / "depth.csv", rows, calc.SCENARIO_FIELDS)
        write_csv(output / "cases.csv", calc.cases(r33_depth), calc.CASE_FIELDS)
        write_csv(output / "issues.csv", issues, ISSUE_FIELDS)
        summary = {"role": "terra_a", "code_status": "PASS", "exit_positions": len(frozen),
                   "distinct_securities": len(prices), "scenario_rows": len(rows),
                   "scenario_limit_relations": dict(sorted(Counter(str(row["limit_relation"]) for row in rows).items())),
                   "source_price_status": prior["source_price_status"], "source_unknown_prices": prior["source_unknown_prices"],
                   "source_event_stop": prior["source_event_stop"], "schedule_slots": prior["schedule_slots"],
                   "schedule_authorization": prior["schedule_authorization"],
                   "account_transition_2020_03_02": "STOP_FE_UNPROVED_DUE_PAYMENT", "last_accepted_close": "2020-02-28",
                   "actual_depth": "UNKNOWN", "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN",
                   "scope": "TEST_ONLY", "limits_fixed_before_price_input_in_program": True,
                   "earlier_price_view_before_limit_publication": True,
                   "historical_sequence_status": HISTORICAL_SEQUENCE_STATUS,
                   "limitations": ["isolated conditional 2020-03-02 example, no account transition",
                                   "no new trades, optimization or annual path", "no joint liquidity across books"]}
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except Exception as error:
        issue = {"security_id": "", "status": "STOP", "action": getattr(error, "action", "role_build"),
                 "reason": getattr(error, "reason", str(error))}
        write_csv(output / "issues.csv", [issue], ISSUE_FIELDS)
        summary = {"role": "terra_a", "code_status": "STOP", "reason": issue["reason"],
                   "path": getattr(error, "path", ""), "last_accepted_close": "2020-02-28",
                   "historical_sequence_status": HISTORICAL_SEQUENCE_STATUS,
                   "account_transition_2020_03_02": "STOP_FE_UNPROVED_DUE_PAYMENT"}
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        raise
    finally:
        if locked is not None:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": digest} for path, digest in sorted(locked.used.items())],
                      ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
