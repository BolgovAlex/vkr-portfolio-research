"""Повтор P22 с двумя замороженными пакетами P27 на равном номинале."""

import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from .. import run as p19
from ..exact_replay import run as p22

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "193396f0878210519d2a028a9214a3d6339ac3914704cd7efa474cdaa248b141"
P22_DECIDE = p22.decide


def checked_inputs():
    lock = (HERE / "implementation.json").read_bytes()
    implementation = json.loads(lock)
    assert set(implementation) == {"protocol.json", "run.py"}
    for name, digest in implementation.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    p27 = p19.second.checked_json(
        HERE.parent / "marked_budget_frontier/result.json",
        protocol["inputs_sha256"]["marked_budget_frontier/result.json"],
    )
    p27_independent = p19.second.checked_json(
        HERE.parent / "marked_budget_frontier/independent_result.json",
        protocol["inputs_sha256"]["marked_budget_frontier/independent_result.json"],
    )
    p22_result = p19.second.checked_json(
        HERE.parent / "exact_replay/result.json",
        protocol["inputs_sha256"]["exact_replay/result.json"],
    )
    return protocol, sha256(lock).hexdigest(), p27, p27_independent, p22_result


def decimal_map(values):
    return {key: D(str(value)) for key, value in values.items()}


def state_matches(held, prices, nav, cash, decision):
    expected_marks = decimal_map(decision["signal_marks_usd"])
    return (
        decimal_map(held) == decimal_map(decision["signal_positions"])
        and D(nav) == D(decision["signal_nav_usd"])
        and D(cash) == D(decision["settled_cash_on_signal_usd"])
        and all(
            key in prices and D(prices[key]) == price
            for key, price in expected_marks.items()
        )
    )


def order_rows(orders):
    return [(key, D(str(q)), D(str(limit))) for key, q, limit in orders]


def frozen_pair(protocol, p27, p22_result):
    state = protocol["state"]
    day = state["signal"]
    found = p27["states"][day]
    diagnostic = found["diagnostic"]
    assert p27["status"] == "complete" and diagnostic["complete"]
    assert (
        diagnostic["status"] == "diagnostic_candidate" and diagnostic["diagnostic_only"]
    )
    selected = diagnostic["selected"]
    assert (
        selected is not None
        and selected["variance_check"]
        and selected["group_growth_check"]
    )
    assert diagnostic["total_budget_cents"] == int(
        D(state["prior_buy_nominal_usd"]) * 100
    )
    native = order_rows(found["native_orders"])
    baseline = order_rows(found["baseline_orders"])
    old = p22_result["books"][state["source_book"]]["execution"][day]["orders"]
    assert baseline == [
        (row["security_id"], D(row["lots"]), D(row["limit_usd"])) for row in old
    ]
    assert [row for row in native if row[1] < 0] == [
        row for row in baseline if row[1] < 0
    ]
    buys = sorted(row for row in native if row[1] > 0)
    assert len({row[0] for row in native}) == len(native)
    assert len({row[0] for row in buys}) == len(buys)
    ids = [row[0] for row in buys]
    decision = p22_result["books"][state["source_book"]]["decisions"][day]
    marks = [D(decision["signal_marks_usd"][key]) for key in ids]
    original = [int(q) for _, q, _ in buys]
    baseline_lots = {key: int(q) for key, q, _ in baseline if q > 0}
    base_vector = [baseline_lots.get(key, 0) for key in ids]
    maximum = max(q * mark for q, mark in zip(base_vector, marks, strict=True))
    caps = [
        min(q, int(maximum // mark)) for q, mark in zip(original, marks, strict=True)
    ]
    assert sum(
        (q * mark for q, mark in zip(base_vector, marks, strict=True)), D(0)
    ) == D(state["prior_buy_nominal_usd"])
    assert selected["alternative"]["lots"] != selected["control"]["lots"]
    for name in ("alternative", "control"):
        package = selected[name]
        assert len(package["lots"]) == len(ids)
        assert all(
            type(q) is int and 0 <= q <= cap
            for q, cap in zip(package["lots"], caps, strict=True)
        )
        assert sum(
            (q * mark for q, mark in zip(package["lots"], marks, strict=True)), D(0)
        ) == D(state["common_buy_nominal_usd"])
        assert package["total_cents"] == int(D(state["common_buy_nominal_usd"]) * 100)
        assert D(package["reserve_usd"]) == D(state["common_buy_reserve_usd"])
        assert package["cash_ok"] and package["caps_ok"] and package["group_bounds_ok"]
    return found, buys, selected


def _same_prefix(book, previous, first, second):
    plain = p19.settlement.plain
    assert plain(book["decisions"][first]) == previous["decisions"][first]
    assert plain(book["execution"][first]) == previous["execution"][first]
    assert plain(book["checkpoints"][second]) == previous["checkpoints"][second]
    assert plain(
        [row for row in book["daily"] if row["date"] <= date.fromisoformat(second)]
    ) == [row for row in previous["daily"] if row["date"] <= second]
    assert plain(
        [row for row in book["fills"] if row[0] <= date.fromisoformat(second)]
    ) == [row for row in previous["fills"] if row[0] <= second]


def _end_book(book, end):
    fields = (
        "settled_cash_usd",
        "unsettled_sales_usd",
        "dividend_receivables_usd",
        "marked_positions_usd",
    )
    point = book["checkpoints"][end]
    result = {key: D(str(point[key])) for key in fields}
    result["nav_usd"] = D(str(point["nav_usd"]))
    assert sum(result[key] for key in fields) == result["nav_usd"]
    return {
        "checkpoints": {end: {**result, "positions": decimal_map(point["positions"])}}
    }


def _execution(book, day):
    execution = book["execution"][day]
    filled = [row for row in execution["orders"] if row["status"] == "filled"]
    return {
        "orders": execution["orders"],
        "status_counts": execution["status_counts"],
        "gross_filled_buys_usd": sum(
            (
                D(str(row["lots"])) * D(str(row["modeled_close_usd"]))
                for row in filled
                if D(str(row["lots"])) > 0
            ),
            D(0),
        ),
        "gross_filled_sales_usd": sum(
            (
                -D(str(row["lots"])) * D(str(row["modeled_close_usd"]))
                for row in filled
                if D(str(row["lots"])) < 0
            ),
            D(0),
        ),
        "filled_fees_usd": sum((D(str(row["fee_usd"])) for row in filled), D(0)),
    }


def run():
    protocol, implementation, p27, independent, previous = checked_inputs()
    state = protocol["state"]
    day, end = state["signal"], state["scheduled_execution"]
    found, buys, selected = frozen_pair(protocol, p27, previous)
    # Независимый результат должен относиться к точной ревизии P27
    assert (
        independent["result_sha256"]
        == protocol["inputs_sha256"]["marked_budget_frontier/result.json"]
    )
    checked = independent["states"][day]["selected"]
    assert checked["alternative"] == selected["alternative"]["lots"]
    assert checked["control"] == selected["control"]["lots"]
    assert checked["total_cents"] == selected["control"]["total_cents"]
    assert D(checked["reserve_usd"]) == D(state["common_buy_reserve_usd"])
    assert previous["status"] == "complete"
    group_state = previous["books"][state["source_book"]]["decisions"][day]
    reference_state = previous["books"]["reference"]["decisions"][day]
    assert decimal_map(group_state["signal_positions"]) != decimal_map(
        reference_state["signal_positions"]
    )
    assert D(group_state["signal_nav_usd"]) == D(state["nav_usd"])
    assert D(group_state["settled_cash_on_signal_usd"]) == D(state["settled_cash_usd"])
    seed_second = previous["scenarios"][day]["independent_first_seed"]
    seen = []

    def decide(
        gate,
        context,
        profile,
        config,
        held,
        prices,
        nav,
        cash,
        fee,
        band,
        seed,
        native,
        use_group,
        settings,
    ):
        args = (
            gate,
            context,
            profile,
            config,
            held,
            prices,
            nav,
            cash,
            fee,
            band,
            seed,
            native,
            use_group,
            settings,
        )
        if seed != seed_second:
            return P22_DECIDE(*args)
        if state_matches(held, prices, nav, cash, reference_state):
            assert (
                not state_matches(held, prices, nav, cash, group_state)
                and not use_group
            )
            return P22_DECIDE(*args)
        assert state_matches(held, prices, nav, cash, group_state)
        assert order_rows(native[1]) == order_rows(found["native_orders"])
        package_name = "alternative" if use_group else "control"
        package = selected[package_name]
        vector = package["lots"]
        called = []

        def fixed(data, fitted, covariance, design_net):
            assert data.names == [row[0] for row in buys]
            assert data.marks == [D(prices[row[0]]) for row in buys]
            assert data.limits == [row[2] for row in buys]
            assert data.original == [int(row[1]) for row in buys]
            assert all(
                0 <= q <= cap for q, cap in zip(vector, data.lot_caps, strict=True)
            )
            assert data.budgets["all"] == D(state["prior_buy_nominal_usd"])
            assert sum(
                (q * mark for q, mark in zip(vector, data.marks, strict=True)), D(0)
            ) == D(state["common_buy_nominal_usd"])
            reserve = sum(
                (
                    q * limit * (1 + fee)
                    for q, limit in zip(vector, data.limits, strict=True)
                ),
                D(0),
            )
            assert reserve == D(state["common_buy_reserve_usd"]) and reserve <= cash
            assert len(design_net) == 768
            called.append(True)
            return vector, {"status": "frozen_p27", "package": package_name}

        with patch.multiple(
            p19.group, group_mixtures=lambda *args: {}, choose_pairs=fixed
        ):
            weights, orders, audit = p22.P19_DECIDE(*args[:-2], True, settings)
        if audit.get("policy_status") == "group":
            assert called == [True]
            expected = [row for row in order_rows(native[1]) if row[1] < 0] + [
                (key, D(q), limit)
                for (key, _, limit), q in zip(buys, vector, strict=True)
                if q
            ]
            assert orders == expected
            actual = p19.order_summary(orders, prices, fee)
            assert actual["buy_marked_usd"] == D(state["common_buy_nominal_usd"])
            assert actual["buy_reserve_at_limits_usd"] == D(
                state["common_buy_reserve_usd"]
            )
            assert D(audit["policy_budget_usd"]) == D(state["prior_buy_nominal_usd"])
            audit["policy_marked_usd"] = str(actual["buy_marked_usd"])
        seen.append(
            {
                "package": package_name,
                "status": audit.get("policy_status"),
                "reason": audit.get("policy_reason"),
                "candidate_callback_count": len(called),
            }
        )
        return weights, orders, audit

    with patch.object(p22, "decide", decide):
        result = p22.run()
    if result["status"] != "complete":
        return {
            "status": "blocked_ledger",
            "protocol_sha256": PROTOCOL_SHA256,
            "implementation_sha256": implementation,
            "matched_comparison": None,
            "gate_attempts": seen,
            "replay": result,
        }
    books = result["books"]
    assert p19.settlement.plain(books["reference"]) == previous["books"]["reference"]
    first = next(iter(previous["books"]["group_first"]["decisions"]))
    for arm in ("group_repeat", "group_first"):
        _same_prefix(books[arm], previous["books"]["group_first"], first, day)
    assert (
        result["scenarios"] == previous["scenarios"]
        and result["trading_dates"] == previous["trading_dates"]
    )
    attempts = {row["package"]: row for row in seen}
    assert len(seen) == 2 and set(attempts) == {"alternative", "control"}
    passed = all(
        row["status"] == "group" and row["candidate_callback_count"] == 1
        for row in seen
    )
    components = {
        name: _end_book(book, end)
        for name, book in (
            ("candidate", books["group_repeat"]),
            ("matched_control", books["group_first"]),
            ("original_second", previous["books"]["group_first"]),
        )
    }
    comparisons = None
    positive = False
    if passed:
        assert not p19.compare_requests(
            books["group_repeat"], books["group_first"], date.fromisoformat(day)
        )
        with localcontext() as money:
            money.prec = 40
            comparisons = {
                "candidate_minus_matched_control": p19.compare(
                    components["candidate"],
                    components["matched_control"],
                    date.fromisoformat(end),
                ),
                "candidate_minus_original_second": p19.compare(
                    components["candidate"],
                    components["original_second"],
                    date.fromisoformat(end),
                ),
                "matched_control_minus_original_second": p19.compare(
                    components["matched_control"],
                    components["original_second"],
                    date.fromisoformat(end),
                ),
            }
            a, b, c = comparisons.values()
            assert a["nav_delta_usd"] + c["nav_delta_usd"] == b["nav_delta_usd"]
            for field in a["nav_components_delta_usd"]:
                assert (
                    a["nav_components_delta_usd"][field]
                    + c["nav_components_delta_usd"][field]
                    == b["nav_components_delta_usd"][field]
                )
            assert abs(
                a["net_log_delta_bps"] + c["net_log_delta_bps"] - b["net_log_delta_bps"]
            ) <= D("1e-30")
        risks = result["local_risk_passed"]
        distinct_fills = [
            row for row in books["group_repeat"]["fills"] if str(row[0]) == end
        ] != [row for row in books["group_first"]["fills"] if str(row[0]) == end]
        positive = bool(
            a["nav_delta_usd"] > 0
            and distinct_fills
            and all(risks["group_repeat"].values())
            and all(risks["group_first"].values())
        )
    return {
        "status": "complete" if passed else "gate_fallback",
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "archive_rule": "same P22 tape, one corrected DVN right",
        "gate_attempts": seen,
        "matched_comparison": comparisons,
        "positive_on_this_prefix": positive,
        "reference_second_state_distinct_and_unchanged": True,
        "first_and_pre_second_prefix_match_p22": True,
        "book_end_components": {
            name: value["checkpoints"][end] for name, value in components.items()
        },
        "second_execution": {
            name: _execution(book, day)
            for name, book in (
                ("candidate", books["group_repeat"]),
                ("matched_control", books["group_first"]),
                ("original_second", previous["books"]["group_first"]),
            )
        },
        "local_risk_passed": result["local_risk_passed"],
        "replay": result,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = (
        json.dumps(
            p19.settlement.plain(run()), ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n"
    ).encode()
    path = HERE / "result.json"
    if args.check:
        assert path.read_bytes() == body
    else:
        with path.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()
