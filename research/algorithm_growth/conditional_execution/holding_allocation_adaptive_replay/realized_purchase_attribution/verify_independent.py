"""Independent exact rational purchase-cohort decomposition from raw tape."""

import argparse
import json
from datetime import date
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

import pandas as pd

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)

HERE = Path(__file__).resolve().parent
FEE = F(3, 10000)


def split_effect(ba, bb, va, vb):
    assert ba > 0 and bb > 0
    norm = min(ba, bb)
    composition = norm * (va / ba - vb / bb)
    size = (va - vb) - composition
    assert composition + size == va - vb
    return norm, composition, size


def verify_case(execution, holding, marks, events):
    assert execution["status"] == "complete"
    bridge = holding.get("holding", holding)
    assert (
        bridge["status"] == "complete" and bridge["common_prefix_end"] == "2021-04-30"
    )
    books = execution["replay"]["books"]
    a, b = (books[k] for k in ("group_repeat", "group_first"))
    start = "2021-03-31"
    trade = "2021-04-01"
    last = "2021-04-30"
    pa, pb = (v["checkpoints"][start] for v in (a, b))
    fields = (
        "nav_usd",
        "settled_cash_usd",
        "unsettled_sales_usd",
        "dividend_receivables_usd",
        "marked_positions_usd",
    )
    assert all(F(pa[k]) == F(pb[k]) for k in fields) and {
        k: F(v) for k, v in pa["positions"].items()
    } == {k: F(v) for k, v in pb["positions"].items()}
    batches = execution.get("execution", execution.get("second_execution"))
    assert batches is not None
    for label, book in [("candidate", a), ("matched_control", b)]:
        assert batches[label]["orders"] == book["execution"][start]["orders"]
    sales = {}
    result = {}
    common = {}
    common_rights = {}
    for label, book in [("candidate", a), ("matched_control", b)]:
        fills = book["execution"][start]["orders"]
        sales[label] = []
        cohort = {}
        buy = fees = F(0)
        for row in fills:
            key = row["security_id"]
            q = F(row["lots"])
            price = F(str(marks.at[(trade, key), "nominal_close_candidate_usd"]))
            limit = F(row["limit_usd"])
            assert price == F(row["modeled_close_usd"]) and q
            permitted = price <= limit if q > 0 else price >= limit
            assert row["status"] == (
                "filled" if permitted else "outside_presubmitted_limit"
            )
            if row["status"] == "filled":
                commission = abs(q) * price * FEE
                assert F(row["fee_usd"]) == commission
                if q > 0:
                    assert key not in cohort
                    cohort[key] = q
                    buy += q * price
                    fees += commission
            else:
                assert row["fee_usd"] is None
            if q < 0:
                sales[label].append(
                    (
                        key,
                        q,
                        limit,
                        row["status"],
                        price,
                        F(row["fee_usd"]) if row["fee_usd"] is not None else None,
                    )
                )
        initial = book["checkpoints"][trade]["positions"]
        pre = {k: F(v) for k, v in pa["positions"].items()}
        prior = pre.copy()
        for key, q, lim, status, price, commission in sales[label]:
            if status == "filled":
                prior[key] = prior.get(key, F(0)) + q
        prior = {k: v for k, v in prior.items() if v}
        initial_counts = {k: F(v) for k, v in initial.items()}
        for k, q in cohort.items():
            prior[k] = prior.get(k, F(0)) + q
        assert prior == initial_counts
        common[label] = {
            k: v - cohort.get(k, F(0))
            for k, v in initial_counts.items()
            if v - cohort.get(k, F(0))
        }
        assert (
            buy > 0
            and sum(
                (
                    q * F(str(marks.at[(trade, k), "nominal_close_candidate_usd"]))
                    for k, q in cohort.items()
                ),
                F(0),
            )
            == buy
        )
        accrue = F(0)
        common_rights[label] = {}
        count = 0
        for day, actions in sorted(events.items()):
            if not date.fromisoformat(trade) < day <= date.fromisoformat(last):
                continue
            for key, event in sorted(actions.items()):
                if key not in initial_counts:
                    continue
                assert (
                    not event.cash_failure
                    and not event.basis_failure
                    and event.event_type == "dividends"
                    and F(str(event.split_ratio)) == 1
                    and not pd.isna(event.payable_on)
                )
                assert event.event_status in (
                    "cash_amount_and_payable_supported",
                    "confirmed_nominal_cash_from_issuer",
                    "primary_cash_and_cta_supported_price_basis",
                )
                rate = F(str(event.cash_usd))
                assert rate > 0
                matches = [
                    x
                    for x in bridge["cash_and_corporate_actions"][label]
                    if x["type"] == "dividend"
                    and x["date"] == str(day)
                    and x["security_id"] == key
                ]
                assert (
                    len(matches) == 1
                    and F(matches[0]["opening_lots"]) == initial_counts[key]
                    and F(matches[0]["cash_per_share_usd"]) == rate
                    and F(matches[0]["receivable_usd"]) == initial_counts[key] * rate
                )
                accrue += cohort.get(key, F(0)) * rate
                remain = common[label].get(key, F(0)) * rate
                if remain:
                    common_rights[label][str(day), key] = remain
                count += 1
        terminal = bridge["daily"][label][-1]
        assert (
            terminal["date"] == last
            and {k: F(v) for k, v in terminal["positions"].items()} == initial_counts
        )
        value = sum(
            (
                q * F(str(marks.at[(last, k), "nominal_close_candidate_usd"]))
                for k, q in cohort.items()
            ),
            F(0),
        )
        payoff = value + accrue - buy - fees
        result[label] = {
            "gross_buys_usd": buy,
            "buy_fees_usd": fees,
            "terminal_value_usd": value,
            "accrued_rights_usd": accrue,
            "purchase_payoff_usd": payoff,
            "cohort": cohort,
            "rights_events_examined": count,
        }
    assert sorted(sales["candidate"]) == sorted(sales["matched_control"])
    assert (
        common["candidate"] == common["matched_control"]
        and common_rights["candidate"] == common_rights["matched_control"]
    )
    a, b = result["candidate"], result["matched_control"]
    delta = a["purchase_payoff_usd"] - b["purchase_payoff_usd"]
    observed = F(
        bridge["contrasts"]["candidate_minus_matched_control"][
            "last_common_nav_delta_usd"
        ]
    )
    assert (
        delta
        == observed
        == F(bridge["daily"]["candidate"][-1]["nav_usd"])
        - F(bridge["daily"]["matched_control"][-1]["nav_usd"])
    )
    norm, composition, size = split_effect(
        a["gross_buys_usd"],
        b["gross_buys_usd"],
        a["purchase_payoff_usd"],
        b["purchase_payoff_usd"],
    )
    return result, {
        "nav_delta_usd": delta,
        "common_gross_buy_usd": norm,
        "composition_usd": composition,
        "size_effect_usd": size,
    }


def archive_check(args):
    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    pr = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(pr)
    assert (
        sha256(pr).hexdigest()
        == "4e67310fbb7574407da716eddb0b8344b3d74177d11bc91678a52131b027001a"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "61d8e470ea9621c670a9ac88f64366f82836bedc8dd474804909e3adca84dd21"
    )
    assert sha256(pr).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    parent, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(parent, accepted, pairs)
    marks, events = tape[:2]
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": result["protocol_sha256"],
        "cases": {},
        "scope": "ex-post arithmetic decomposition of frozen actual purchases, not feasible re-execution or causal trading policy",
    }
    for case in protocol["cases"]:
        execution = json.loads((HERE.parent / case["execution_result"]).read_bytes())
        holding = json.loads((HERE.parent / case["holding_result"]).read_bytes())
        branches, decomposition = verify_case(execution, holding, marks, events)
        expected = result["cases"][case["name"]]
        for label in ("candidate", "matched_control"):
            for key in (
                "gross_buys_usd",
                "buy_fees_usd",
                "terminal_value_usd",
                "accrued_rights_usd",
                "purchase_payoff_usd",
            ):
                assert branches[label][key] == F(
                    expected["branches"][label][key]["exact"]
                )
        for key, value in decomposition.items():
            assert value == F(expected[key]["exact"])
        out["cases"][case["name"]] = {
            "branches": {
                label: {k: str(v) for k, v in row.items() if k != "cohort"}
                for label, row in branches.items()
            },
            **{k: str(v) for k, v in decomposition.items()},
        }
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P37 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    n, c, s = split_effect(F(100), F(80), F(5), F(2))
    assert n == 80 and c == 2 and s == 1
    print("synthetic matched-gross decomposition passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--result-sha256")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.result_sha256:
        parser.error("frozen result SHA required")
    archive_check(args)


if __name__ == "__main__":
    main()
