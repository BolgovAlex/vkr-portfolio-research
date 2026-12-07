"""Повтор заранее выбранной пары P33 и удержание после исполнения."""

import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from .. import run as p19
from ..exact_replay import run as p22
from ..hold_matched_positions import run as p31
from ..matched_budget_replay import run as p29
from ..supported_cash_hold import run as p31a

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "2a945419e67ed40e0bfdaa6ab92d1e0ba09dea1e381c95091a351adb6a06debb"
P22_DECIDE = p22.decide


def checked_inputs(require_implementation):
    path = HERE / "implementation.json"
    lock = path.read_bytes() if path.exists() else None
    if lock is None:
        assert not require_implementation
    else:
        files = json.loads(lock)
        assert set(files) == {"protocol.json", "run.py"}
        for name, digest in files.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)

    def load(name):
        return p19.second.checked_json(
            HERE.parent / name, protocol["inputs_sha256"][name]
        )

    return (
        protocol,
        load("short_horizon_selection/result.json"),
        load("short_horizon_selection/independent_result.json"),
        load("exact_replay/result.json"),
        None if lock is None else sha256(lock).hexdigest(),
    )


def frozen_pair(protocol, source, independent, previous):
    state = protocol["state"]
    day = state["signal"]
    entry = source["states"][day]
    result = entry["summary"]
    chosen = result["selected"]
    verify = independent["states"][day]["selected"]
    assert (
        source["status"] == "complete"
        and result["complete"]
        and result["status"] == "robust_candidate"
    )
    assert (
        independent["result_sha256"]
        == protocol["inputs_sha256"]["short_horizon_selection/result.json"]
    )
    assert independent["states"][day]["robust_candidates"] == 1 and verify["robust"]
    assert entry["ids"] == verify["ids"] == sorted(set(entry["ids"]))
    assert (
        chosen["candidate_lots"] == verify["candidate_lots"]
        and chosen["control_lots"] == verify["control_lots"]
    )
    assert chosen["candidate_lots"] != chosen["control_lots"]
    assert (
        chosen["total_cents"]
        == verify["total_cents"]
        == int(D(state["common_buy_nominal_usd"]) * 100)
    )
    for side in ("candidate", "control"):
        assert (
            D(chosen["reserves_usd"][side])
            == D(verify[side + "_reserve_usd"])
            == D(state["common_buy_reserve_usd"])
        )
    assert chosen["annual_growth_pass"] is False and chosen["annual_failing_masks"] == [
        "small_capacity"
    ]
    assert chosen["design_mean_log_gaps"]["small_capacity"] < 0
    assert verify["annual_failing_masks"] == chosen["annual_failing_masks"]
    assert verify["annual_gaps"] == chosen["design_mean_log_gaps"]
    assert (
        chosen["robustness"]["passes_strict_guard"]
        and chosen["robustness"]["worst_k1_usd"] > 0
    )
    independent_p22 = p19.second.checked_json(
        HERE.parent / "exact_replay/independent_result.json",
        protocol["inputs_sha256"]["exact_replay/independent_result.json"],
    )
    assert (
        independent_p22["result_sha256"]
        == protocol["inputs_sha256"]["exact_replay/result.json"]
    )
    old_point = previous["books"][state["source_book"]]["checkpoints"][
        state["scheduled_execution"]
    ]
    old_check = independent_p22["branches"][state["source_book"]]
    assert old_check["last_date"] == state["scheduled_execution"]
    for field, independent_field in (
        ("nav_usd", "nav_usd"),
        ("settled_cash_usd", "cash_usd"),
        ("unsettled_sales_usd", "pending_sales_usd"),
        ("dividend_receivables_usd", "dividend_receivables_usd"),
        ("marked_positions_usd", "marked_positions_usd"),
    ):
        assert D(old_point[field]) == D(old_check[independent_field])
    old = previous["books"][state["source_book"]]["execution"][day]["orders"]
    assert p29.order_rows(entry["source_baseline_orders"]) == [
        (r["security_id"], D(r["lots"]), D(r["limit_usd"])) for r in old
    ]
    return entry, chosen


def decision_wrapper(protocol, entry, chosen, previous, seen):
    state = protocol["state"]
    day = state["signal"]
    group_state = previous["books"][state["source_book"]]["decisions"][day]
    reference_state = previous["books"]["reference"]["decisions"][day]
    assert p29.decimal_map(group_state["signal_positions"]) != p29.decimal_map(
        reference_state["signal_positions"]
    )
    assert D(group_state["signal_nav_usd"]) == D(state["nav_usd"])
    assert D(group_state["settled_cash_on_signal_usd"]) == D(state["settled_cash_usd"])
    seed_second = previous["scenarios"][day]["independent_first_seed"]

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
        if p29.state_matches(held, prices, nav, cash, reference_state):
            assert not use_group and not p29.state_matches(
                held, prices, nav, cash, group_state
            )
            return P22_DECIDE(*args)
        assert p29.state_matches(held, prices, nav, cash, group_state)
        native_orders = p29.order_rows(native[1])
        buys = sorted(row for row in native_orders if row[1] > 0)
        sales = [row for row in native_orders if row[1] < 0]
        baseline = p29.order_rows(entry["source_baseline_orders"])
        assert sales == [row for row in baseline if row[1] < 0]
        ids = [row[0] for row in buys]
        assert ids == entry["ids"] and len(set(ids)) == len(ids)
        assert all(row[1] == int(row[1]) and row[1] > 0 for row in buys)
        original = [int(row[1]) for row in buys]
        marks = [D(prices[key]) for key in ids]
        base_lots = {key: int(q) for key, q, _ in baseline if q > 0}
        base = [base_lots.get(key, 0) for key in ids]
        maximum = max(q * mark for q, mark in zip(base, marks, strict=True))
        caps = [
            min(q, int(maximum // mark))
            for q, mark in zip(original, marks, strict=True)
        ]
        assert sum((q * mark for q, mark in zip(base, marks, strict=True)), D(0)) == D(
            state["original_buy_nominal_usd"]
        )
        # Оба пакета замораживаются и сверяются до первого допуска
        for label in ("candidate", "control"):
            vector = chosen[label + "_lots"]
            assert len(vector) == len(ids) and all(
                type(q) is int and 0 <= q <= cap
                for q, cap in zip(vector, caps, strict=True)
            )
            assert sum(
                (q * mark for q, mark in zip(vector, marks, strict=True)), D(0)
            ) == D(state["common_buy_nominal_usd"])
            assert (
                sum(
                    (
                        q * row[2] * (1 + fee)
                        for q, row in zip(vector, buys, strict=True)
                    ),
                    D(0),
                )
                == D(state["common_buy_reserve_usd"])
                <= cash
            )
        label = "candidate" if use_group else "control"
        vector = chosen[label + "_lots"]
        called = []

        def fixed(data, fitted, covariance, design_net):
            assert data.names == ids and data.marks == marks
            assert (
                data.limits == [row[2] for row in buys]
                and data.original == original
                and data.lot_caps == caps
            )
            assert data.baseline == base and data.budgets["all"] == D(
                state["original_buy_nominal_usd"]
            )
            assert len(design_net) == 768
            called.append(True)
            return vector, {
                "status": "frozen_p33",
                "package": label,
                "annual_growth_pass": chosen["annual_growth_pass"],
                "annual_failing_masks": chosen["annual_failing_masks"],
                "annual_design_gaps": chosen["design_mean_log_gaps"],
            }

        with patch.multiple(
            p19.group, group_mixtures=lambda *args: {}, choose_pairs=fixed
        ):
            weights, orders, audit = p22.P19_DECIDE(*args[:-2], True, settings)
        if audit.get("policy_status") == "group":
            assert called == [True]
            expected = sales + [
                (key, D(q), limit)
                for (key, _, limit), q in zip(buys, vector, strict=True)
                if q
            ]
            assert orders == expected
            summary = p19.order_summary(orders, prices, fee)
            assert summary["buy_marked_usd"] == D(state["common_buy_nominal_usd"])
            assert summary["buy_reserve_at_limits_usd"] == D(
                state["common_buy_reserve_usd"]
            )
            assert D(audit["policy_budget_usd"]) == D(state["original_buy_nominal_usd"])
            audit["policy_marked_usd"] = str(summary["buy_marked_usd"])
        seen.append(
            {
                "package": label,
                "status": audit.get("policy_status"),
                "reason": audit.get("policy_reason"),
                "candidate_callback_count": len(called),
            }
        )
        return weights, orders, audit

    return decide


def start_book(source, arm, start):
    """Восстановить обязательства и позиции одного счета P22 на закрытии."""
    source = p19.settlement.plain(source)
    book = source["books"][arm]
    point = book["checkpoints"][start]
    positions = {k: D(v) for k, v in point["positions"].items()}
    sales = {
        date.fromisoformat(day): rows
        for day, rows in book["sale_proceeds_by_release"].items()
        if day > start
    }
    claims = []
    for row in source["ending_dividend_claims"][arm]:
        item = dict(row)
        item["origin"] = "initial"
        item["receivable_usd"] = D(item["receivable_usd"])
        item["payable_on"] = date.fromisoformat(item["payable_on"])
        assert item["payable_on"] > date.fromisoformat(start)
        claims.append(item)
    assert sum(
        (D(row["net_sale_receivable_usd"]) for rows in sales.values() for row in rows),
        D(0),
    ) == D(point["unsettled_sales_usd"])
    assert sum((row["receivable_usd"] for row in claims), D(0)) == D(
        point["dividend_receivables_usd"]
    )
    assert sum((D(point[field]) for field in p31.FIELDS), D(0)) == D(point["nav_usd"])
    return {
        "positions": positions,
        "cash": D(point["settled_cash_usd"]),
        "sales": sales,
        "claims": claims,
        "initial": {key: D(point[key]) for key in ("nav_usd", *p31.FIELDS)},
    }


def hold_books(protocol, replay, previous):
    state = protocol["state"]
    start = state["scheduled_execution"]
    parent, _, _ = p31.checked_inputs(True)
    marks, events, dates = p31.input_tape(parent)
    assert str(dates[0]) == start and str(dates[-1]) == state["terminal_signal"]
    assert len(dates) - 1 == state["sessions_after_execution"]
    books = {
        "candidate": start_book(replay, "group_repeat", start),
        "matched_control": start_book(replay, "group_first", start),
        "original_second": start_book(previous, "group_first", start),
    }
    original = p31.actions_for_day
    adapted = {}

    def apply_supported(day, book, mark_arg, events_arg):
        translated = dict(events_arg.get(day, {}))
        for key, action in translated.items():
            if key in book["positions"] and p31a.supported_action(day, action):
                translated[key] = p31a.adapted_action(action)
                adapted[(str(day), key)] = {
                    "date": day,
                    "security_id": key,
                    "source_status": action.event_status,
                    "normalized_status": translated[key].event_status,
                    "cash_per_share_usd": D(str(action.cash_usd)),
                    "payable_on": str(action.payable_on),
                    "event_evidence": action.event_evidence,
                }
        return original(day, book, mark_arg, {day: translated})

    with patch.object(p31, "actions_for_day", apply_supported):
        histories, flows, drawdown, stops = p31.hold(books, marks, events, dates)
    contrasts = p31.contrasts(histories)
    end = histories["candidate"][-1]["date"]
    complete = not stops and end == dates[-1]
    return {
        "status": "complete" if complete else "blocked_input",
        "common_prefix_end": end,
        "terminal_signal": dates[-1],
        "stops": stops,
        "daily": histories,
        "cash_and_corporate_actions": flows,
        "maximum_observed_drawdown_since_initial": drawdown,
        "supported_cash_adaptations": list(adapted.values()),
        "contrasts": contrasts,
    }


def run():
    protocol, source, independent, previous, implementation = checked_inputs(True)
    entry, chosen = frozen_pair(protocol, source, independent, previous)
    seen = []
    wrapper = decision_wrapper(protocol, entry, chosen, previous, seen)
    with patch.object(p22, "decide", wrapper):
        replay = p22.run()
    out = {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "selected_p33": chosen,
        "gate_attempts": seen,
        "replay": replay,
        "execution_contrasts": None,
        "holding": None,
    }
    if replay["status"] != "complete":
        return {**out, "status": "blocked_ledger"}
    state = protocol["state"]
    day, end = state["signal"], state["scheduled_execution"]
    books = replay["books"]
    assert p19.settlement.plain(books["reference"]) == previous["books"]["reference"]
    assert (
        replay["scenarios"] == previous["scenarios"]
        and replay["trading_dates"] == previous["trading_dates"]
    )
    first = next(iter(previous["books"]["group_first"]["decisions"]))
    for arm in ("group_repeat", "group_first"):
        p29._same_prefix(books[arm], previous["books"]["group_first"], first, day)
        assert p19.settlement.plain(
            [
                row
                for row in books[arm]["dated_rights"]
                if row["date"] <= date.fromisoformat(day)
            ]
        ) == [
            row
            for row in previous["books"]["group_first"]["dated_rights"]
            if row["date"] <= day
        ]
    assert len(seen) == 2 and {row["package"] for row in seen} == {
        "candidate",
        "control",
    }
    pretrade_passed = all(
        row["status"] == "group" and row["candidate_callback_count"] == 1
        for row in seen
    )
    risks = replay["local_risk_passed"]
    passed = (
        pretrade_passed
        and all(risks["group_repeat"].values())
        and all(risks["group_first"].values())
    )
    out["execution"] = {
        name: p29._execution(book, day)
        for name, book in (
            ("candidate", books["group_repeat"]),
            ("matched_control", books["group_first"]),
            ("original_second", previous["books"]["group_first"]),
        )
    }
    if not passed:
        return {
            **out,
            "status": "posttrade_risk_failed" if pretrade_passed else "gate_fallback",
        }
    assert not p19.compare_requests(
        books["group_repeat"], books["group_first"], date.fromisoformat(day)
    )
    by_side = {
        "candidate": p29._end_book(books["group_repeat"], end),
        "matched_control": p29._end_book(books["group_first"], end),
        "original_second": p29._end_book(previous["books"]["group_first"], end),
    }
    pairs = (
        ("candidate", "matched_control"),
        ("candidate", "original_second"),
        ("matched_control", "original_second"),
    )
    comparisons = {
        a + "_minus_" + b: p19.compare(by_side[a], by_side[b], date.fromisoformat(end))
        for a, b in pairs
    }
    out["execution_contrasts"] = comparisons
    holding = hold_books(protocol, replay, previous)
    out["holding"] = holding
    distinct_fills = [
        row for row in books["group_repeat"]["fills"] if str(row[0]) == end
    ] != [row for row in books["group_first"]["fills"] if str(row[0]) == end]
    for key, comparison in comparisons.items():
        initial = holding["contrasts"][key]
        assert initial["initial_nav_delta_usd"] == comparison["nav_delta_usd"]
        assert all(
            holding["daily"][key.split("_minus_")[0]][0][field]
            - holding["daily"][key.split("_minus_")[1]][0][field]
            == comparison["nav_components_delta_usd"][field]
            for field in p31.FIELDS
        )
    a = comparisons["candidate_minus_matched_control"]
    b = comparisons["candidate_minus_original_second"]
    c = comparisons["matched_control_minus_original_second"]
    assert a["nav_delta_usd"] + c["nav_delta_usd"] == b["nav_delta_usd"]
    assert all(
        a["nav_components_delta_usd"][field] + c["nav_components_delta_usd"][field]
        == b["nav_components_delta_usd"][field]
        for field in p31.FIELDS
    )
    return {
        **out,
        "status": holding["status"],
        "distinct_fills": distinct_fills,
        "candidate_positive_at_terminal": holding["contrasts"][
            "candidate_minus_matched_control"
        ]["last_common_nav_delta_usd"]
        > 0
        if holding["status"] == "complete" and distinct_fills
        else None,
        "scope": "Одна зафиксированная пара на условной архивной ленте, без дальнейших сделок и утверждения о годовом риске",
    }


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.preflight:
        protocol, source, independent, previous, implementation = checked_inputs(False)
        entry, chosen = frozen_pair(protocol, source, independent, previous)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "implementation_sha256": implementation,
                    "signal": entry["signal"],
                    "ids": len(entry["ids"]),
                    "annual_growth_pass": chosen["annual_growth_pass"],
                }
            )
        )
        return
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        result = run()
    body = (
        json.dumps(
            p19.settlement.plain(result), ensure_ascii=False, indent=2, allow_nan=False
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
