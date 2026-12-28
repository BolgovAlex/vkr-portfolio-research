"""Повторить первые две заявки групповой и контрольных политик."""

import csv
import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from functools import lru_cache
from hashlib import sha256
from inspect import getfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import (
    run as cash_prefix,
)
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import (
    run as group,
)
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget_cash_second import (
    run as second,
)
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget_cash_trial import (
    run as trial,
)
from research.algorithm_growth.conditional_execution.holding_allocation_sale_settlement import (
    run as settlement,
)

from . import policy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ANNUAL = cash_prefix.annual
GATE = cash_prefix.GATE
PROTOCOL_SHA256 = "78615936164d2b9f1a34d76c1bc07f9c2c938fc7e3410b7fce9d911c2c2e02ee"
DVN_CASH_SHA256 = "b2d2019aaff4f20ce564f525202af8cbc4816a0fec959ec94c89097ea6b2bbe4"
CASH_FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)


def load_protocol():
    protocol = second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    assert (
        Path.cwd().name
        == f"vkr-portfolio-research-{protocol['native_source_snapshot']}"
    )
    prior = second.checked_json(
        cash_prefix.HERE / "result.json", protocol["p4_result_sha256"]
    )
    second_result = second.checked_json(
        second.HERE / "result.json", protocol["p17_result_sha256"]
    )
    for module, key, name in (
        (trial, "p15_result_sha256", "result.json"),
        (group, "group_runner_sha256", "run.py"),
    ):
        settlement.checked_bytes(module.HERE / name, protocol[key])
    path = ROOT / "research/stages/s04/next/month_end_application.csv"
    settlement.checked_bytes(path, protocol["calendar_sha256"])
    with path.open(newline="") as stream:
        calendar = list(csv.DictReader(stream))
    last_previous = max(second_result["source"]["execution_pairs"])
    rows = [row for row in calendar if row["signal_date"] > last_previous][:2]
    pairs = {
        date.fromisoformat(row["signal_date"]): date.fromisoformat(row["trade_date"])
        for row in rows
    }
    market = protocol["market"]
    assert pairs == {
        date.fromisoformat(market[f"{tag}_signal"]): date.fromisoformat(
            market[f"{tag}_execution"]
        )
        for tag in ("first", "second")
    }
    return protocol, prior["source"], pairs


def inputs(protocol, accepted, pairs):
    market = protocol["market"]
    origin = date.fromisoformat(market["calibration_origin"])
    final = date.fromisoformat(market["full_tape_end"])
    first = min(pairs)
    end = date.fromisoformat(market["last_mark"])
    assert end == max(pairs.values())
    plan_path = ANNUAL.HERE / "protocol.json"
    settlement.checked_bytes(plan_path, accepted["native_annual_protocol_sha256"])
    plan = ANNUAL.paired.load_json(plan_path)
    assert (plan["origin"], plan["terminal"], plan["sessions"]) == (
        str(origin),
        str(final),
        252,
    )

    settings, config, rule, seeds = ANNUAL.STRESS.annual.execution_settings(
        ANNUAL.paired.load_json(ANNUAL.STRESS.PROTOCOL)
    )
    profile = config["profiles"][market["risk_profile"]]
    assert profile == accepted["risk_profile"]
    assert D(settings["initial_capital_usd"]) == D(market["starting_settled_cash_usd"])
    assert D(str(settings["commission_bps_per_side"])) == D(market["fee_bps"])
    assert market["positions_at_start"] == {}

    price_plan = ANNUAL.price_model.load_plan()
    benchmark, benchmark_hash = ANNUAL.price_model.benchmark(price_plan)
    assert benchmark_hash == accepted["benchmark_sha256"]
    calibration = ANNUAL.price_model.calibration(price_plan, benchmark, benchmark_hash)
    calibration_path = ANNUAL.HERE / "calibration.json"
    settlement.checked_bytes(calibration_path, accepted["market_calibration_sha256"])
    assert calibration == ANNUAL.paired.load_json(calibration_path)
    original, windows, rights, source_module = ANNUAL.native_inputs(origin, final, rule)
    for module, key in (
        (ANNUAL, "native_replay_sha256"),
        (source_module, "nominal_year_sha256"),
        (GATE, "ledger_gate_sha256"),
        (cash_prefix.DEVELOPMENT, "development_sha256"),
    ):
        settlement.checked_bytes(Path(getfile(module)), accepted[key])
    dates = ANNUAL.STRESS.annual.exchange_dates(origin, plan["sessions"], 0)
    assert dates[-1] == final and list(dates) == list(original[3])
    assert list(windows) == sorted(original[2])
    regime = calibration["regimes"][market["regime"]]
    assert (
        market["access"] == accepted["access"] == "base"
        and market["regime"] == accepted["regime"]
    )
    scenarios, models, _ = ANNUAL.price_model.replace_market(
        original,
        windows,
        dates,
        benchmark,
        regime,
        rule["historical_sessions"],
        price_plan["access_rolling_sessions"],
        calibration["access_return_threshold"],
    )
    native, settings = GATE.through(
        scenarios[ANNUAL.price_model.ACCESS[0]],
        {**settings, "first_session": str(first)},
        end,
    )
    marks, events, signals, clocks, *rest = native
    clipped = (
        marks,
        events,
        {day: signals[day] for day in pairs},
        {day: clock for day, clock in clocks.items() if first <= day <= end},
        *rest,
    )
    actual = {}
    for day, execution in pairs.items():
        frame = signals[day]
        actual[day] = pd.Timestamp(frame.next_scheduled_session.iloc[0]).date()
        assert frame.signal_date.dt.date.eq(day).all()
        assert frame.signal_at_utc.min() >= clocks[day]
        assert frame.signal_at_utc.max() < clocks[execution]
    assert actual == pairs
    ordinal = {day: index for index, day in enumerate(windows)}
    design = {day: seeds["selection_seed"] + ordinal[day] for day in pairs}
    evaluation = {day: seeds["evaluation_seed"] + 100 * ordinal[day] for day in pairs}
    for day in pairs:
        assert protocol["seeds"][str(day)] == {
            "design": design[day],
            "independent_start": evaluation[day],
        }
    return (
        clipped,
        settings,
        models,
        rights,
        config,
        rule,
        profile,
        seeds["grid"],
        design,
        evaluation,
    )


def verify_draws(seed, evaluation_seed, context, config):
    names, _, law, _, _, _, source_hash = context
    blocks = config["sessions_per_year"] // config["block_sessions"]
    count, chunk = divmod(config["evaluation_paths"], 256)
    assert chunk == 0 and blocks == 12
    starts = np.random.default_rng(seed).integers(
        0, len(law), (config["selection_paths"], blocks)
    )
    assert GATE.ledger_hash(starts.tolist()) == source_hash
    design_keys = {tuple(row) for row in starts.tolist()}
    eval_keys = set()
    for offset in range(count):
        generator = np.random.default_rng(evaluation_seed + offset)
        keys = {
            tuple(row)
            for row in generator.integers(0, len(law), (256, blocks)).tolist()
        }
        assert len(keys) == 256 and not (keys & eval_keys)
        eval_keys.update(keys)
    assert len(design_keys) == len(starts) and not (design_keys & eval_keys)
    return {
        "roster_count": len(names),
        "law_sha256": trial.array_hash(law),
        "design_start_indices_sha256": source_hash,
        "design_seed": seed,
        "independent_first_seed": evaluation_seed,
        "design_count": len(design_keys),
        "independent_count": len(eval_keys),
        "overlap": 0,
    }


def order_summary(orders, marks, fee):
    return {
        "orders": len(orders),
        "buys": sum(q > 0 for _, q, _ in orders),
        "sells": sum(q < 0 for _, q, _ in orders),
        "buy_marked_usd": sum((q * marks[key] for key, q, _ in orders if q > 0), D(0)),
        "buy_reserve_at_limits_usd": sum(
            (q * limit * (1 + fee) for _, q, limit in orders if q > 0), D(0)
        ),
    }


def compare(left, right, last):
    point_a, point_b = left["checkpoints"][str(last)], right["checkpoints"][str(last)]
    a, b = point_a["nav_usd"], point_b["nav_usd"]
    parts = {key: point_a[key] - point_b[key] for key in CASH_FIELDS}
    assert sum(parts.values()) == a - b
    return {
        "nav_delta_usd": a - b,
        "net_log_delta_bps": (a.ln() - b.ln()) * 10000,
        "nav_components_delta_usd": parts,
        "terminal_positions_equal": point_a["positions"] == point_b["positions"],
    }


def compare_requests(left, right, day):
    return [
        (row["security_id"], row["lots"], row["limit_usd"])
        for row in left["execution"][str(day)]["orders"]
    ] == [
        (row["security_id"], row["lots"], row["limit_usd"])
        for row in right["execution"][str(day)]["orders"]
    ]


def load_dvn_cash():
    correction = second.checked_json(HERE / "dvn_cash.json", DVN_CASH_SHA256)
    assert correction["protocol_sha256"] == PROTOCOL_SHA256
    blocked = second.checked_json(
        HERE / "result.json", correction["blocked_result_sha256"]
    )
    assert blocked["status"] == "blocked_ledger"
    event = correction["event"]
    assert set(blocked["stops"]) == set(blocked["books"])
    assert all(
        row["day"] == event["ex_date"]
        and row["key"] == event["security_id"]
        and row["reason"] == correction["source_row"]["prior_status"]
        for row in blocked["stops"].values()
    )
    return correction, blocked


def correct_dvn_cash(tape, correction):
    marks, events, *rest = tape
    event = correction["event"]
    old = correction["source_row"]
    day, key = date.fromisoformat(event["ex_date"]), event["security_id"]
    action = events[day][key]
    assert action.event_type == "dividends" and action.split_ratio == 1
    assert (action.source_symbol, action.v1_security_id) == (
        event["ticker"],
        event["issuer_id"],
    )
    assert action.event_status == old["prior_status"]
    assert bool(action.cash_failure) == old["cash_failure_before"]
    assert bool(action.basis_failure) == old["basis_failure_before"]
    assert D(str(action.cash_usd)) == D(old["prior_placeholder_usd"]) and pd.isna(
        action.payable_on
    )
    assert not action.event_evidence and not action.cash_source_grade
    rows = pd.read_parquet(
        Path.cwd() / "research/data_foundation/s04/development_path_events.parquet",
        columns=["security_id", "date"],
        filters=[("security_id", "=", key)],
    )
    assert rows.date.eq(pd.Timestamp(day)).sum() == old["source_rows_on_ex_date"]
    cash = D(event["cash_per_share_usd"])
    assert cash == D(event["fixed_cash_per_share_usd"]) + D(
        event["variable_cash_per_share_usd"]
    )
    assert (
        day
        < date.fromisoformat(event["record_date"])
        <= date.fromisoformat(event["payable_on"])
    )
    updated = action._replace(
        cash_failure=False,
        cash_usd=float(cash),
        payable_on=pd.Timestamp(event["payable_on"]),
        event_status="verified_cash_issuer_2021",
        event_evidence=correction["sources"]["issuer_variable"],
        cash_source_grade="issuer_primary",
    )
    return (marks, {**events, day: {**events[day], key: updated}}, *rest)


def verify_prefix_before_amendment(books, correction, blocked):
    day = date.fromisoformat(correction["event"]["ex_date"])
    checks = {}
    for arm, book in books.items():
        before = blocked["books"][arm]
        daily = [row for row in book["daily"] if row["date"] < day]
        fills = [row for row in book["fills"] if row[0] < day]
        assert settlement.plain(daily) == before["daily"]
        assert settlement.plain(fills) == before["fills"]
        for key in before["decisions"]:
            assert settlement.plain(book["decisions"][key]) == before["decisions"][key]
            assert settlement.plain(book["execution"][key]) == before["execution"][key]
        for key, point in before["checkpoints"].items():
            assert settlement.plain(book["checkpoints"][key]) == point
        checks[arm] = {
            "daily_marks": len(daily),
            "fills": len(fills),
            "batches": len(before["decisions"]),
        }
    return checks


def run(dvn_cash=False):
    protocol, accepted, pairs = load_protocol()
    first, next_signal = pairs
    end = pairs[next_signal]
    market = protocol["market"]
    initial = D(market["starting_settled_cash_usd"])
    cap = D(protocol["policy_settings"]["target_equity_cap"])
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        TemporaryDirectory() as workspace,
    ):
        money.prec = 40
        (
            tape,
            settings,
            models,
            rights,
            config,
            rule,
            profile,
            grid,
            design_seed,
            evaluation_seed,
        ) = inputs(protocol, accepted, pairs)
        if dvn_cash:
            correction, blocked = load_dvn_cash()
            tape = correct_dvn_cash(tape, correction)
        seed_to_day = {seed: day for day, seed in evaluation_seed.items()}
        native_choose = ANNUAL.bounded_orders(profile, config, seed_to_day, cap, grid)
        retries, scenarios, books, cash_receipts = [], {}, {}, {}

        @lru_cache(maxsize=2)
        def design_at(day):
            context = ANNUAL.year.retry_certified_design(
                models[day], rule, config, design_seed[day], retries
            )
            scenarios[str(day)] = verify_draws(
                design_seed[day], evaluation_seed[day], context, config
            )
            names, history, law, cov, targets, factors, token = context
            path = Path(workspace) / f"{day}.npy"
            np.save(path, factors, allow_pickle=False)
            return (
                names,
                history,
                law,
                cov,
                targets,
                np.load(path, mmap_mode="r", allow_pickle=False),
                token,
            )

        with (
            rights.adapt(),
            patch.multiple(
                cash_prefix,
                FIRST=first,
                SECOND=next_signal,
                END=end,
                EXECUTIONS=pairs,
            ),
            patch.multiple(
                GATE,
                ORIGIN=first,
                independent_assess=cash_prefix.DEVELOPMENT.active_independent_assess,
            ),
        ):
            for arm, methods in protocol["branches"].items():
                method_at = dict(zip(pairs, methods, strict=True))

                def choose(
                    context,
                    profile_arg,
                    config_arg,
                    method,
                    held,
                    prices,
                    nav,
                    cash,
                    fee,
                    band,
                    fractions,
                    seed,
                    method_at=method_at,
                ):
                    day = seed_to_day[seed]
                    assert method == "equal" and fee == D(market["fee_bps"]) / 10000
                    native = native_choose(
                        context,
                        profile_arg,
                        config_arg,
                        method,
                        held,
                        prices,
                        nav,
                        cash,
                        fee,
                        band,
                        fractions,
                        seed,
                    )
                    weights, orders, audit = policy.decide(
                        GATE,
                        context,
                        profile_arg,
                        config_arg,
                        held,
                        prices,
                        nav,
                        cash,
                        fee,
                        band,
                        seed,
                        native,
                        method_at[day] == "group",
                        protocol["policy_settings"],
                    )
                    assert (
                        order_summary(orders, prices, fee)["buy_reserve_at_limits_usd"]
                        <= cash
                    )
                    return (
                        weights,
                        orders,
                        {
                            **audit,
                            "requested_rule": method_at[day],
                            "native_order_summary": order_summary(
                                native[1], prices, fee
                            ),
                            "order_summary": order_summary(orders, prices, fee),
                        },
                    )

                with patch.object(GATE, "choose_orders", choose):
                    account = GATE.ledger_case(
                        "equal",
                        tape,
                        settings,
                        design_at,
                        evaluation_seed.__getitem__,
                        grid,
                        config,
                        profile,
                    )
                    book = cash_prefix.pack_book(account, tape)
                for day, (weights, _) in account[3].items():
                    decision = book["decisions"][str(day)]
                    decision.pop("order_encoding", None)
                    decision.pop("native_target_weights", None)
                    decision["weights_used_to_rebuild_orders"] = {
                        key: value for key, value in weights.items() if value
                    }
                books[arm] = book
                cash_receipts[arm] = settlement.cash_transitions(book, initial)

        result = {
            "protocol_sha256": PROTOCOL_SHA256,
            "status": "complete",
            "trading_dates": [str(day) for day in tape[3]],
            "scenarios": scenarios,
            "solver_retries": retries,
            "books": books,
            "ending_dividend_claims": {
                arm: values[1] for arm, values in cash_receipts.items()
            },
        }
        if dvn_cash:
            result["cash_amendment_sha256"] = DVN_CASH_SHA256
            result["prefix_before_amendment"] = verify_prefix_before_amendment(
                books, correction, blocked
            )
        stops = {
            arm: book["engine"]["unknown"]
            for arm, book in books.items()
            if book["engine"]["unknown"] is not None
        }
        if stops:
            return {**result, "status": "blocked_ledger", "stops": stops}

        for arm, book in books.items():
            assert book["engine"]["last_completed_session"] == str(end)
            assert book["accounting"]["independent_signal_batches"] == 2
            for day in pairs:
                point = book["checkpoints"][str(day)]
                decision = book["decisions"][str(day)]
                assert D(decision["signal_nav_usd"]) == point["nav_usd"]
                assert (
                    D(decision["settled_cash_on_signal_usd"])
                    == point["settled_cash_usd"]
                )
            result.setdefault("cash_flows_at_end", {})[arm] = second.checkpoint_flows(
                book,
                cash_receipts[arm][0],
                end,
                initial,
            )
        repeat, first_only, control = (
            books[name] for name in ("group_repeat", "group_first", "reference")
        )
        assert repeat["decisions"][str(first)] == first_only["decisions"][str(first)]
        assert repeat["execution"][str(first)] == first_only["execution"][str(first)]
        assert (
            repeat["checkpoints"][str(next_signal)]
            == first_only["checkpoints"][str(next_signal)]
        )
        assert [r for r in repeat["daily"] if r["date"] <= next_signal] == [
            r for r in first_only["daily"] if r["date"] <= next_signal
        ]
        assert [r for r in repeat["fills"] if r[0] <= next_signal] == [
            r for r in first_only["fills"] if r[0] <= next_signal
        ]
        risks = {
            arm: {
                day: decision["status"] == cash_prefix.PASS
                and decision.get("after_trade", {}).get("fixed_target_passed", False)
                for day, decision in book["decisions"].items()
            }
            for arm, book in books.items()
        }
        distinct = not compare_requests(repeat, first_only, next_signal)
        left_to_middle = compare(repeat, first_only, end)
        middle_to_right = compare(first_only, control, end)
        left_to_right = compare(repeat, control, end)
        assert (
            left_to_middle["nav_delta_usd"] + middle_to_right["nav_delta_usd"]
            == left_to_right["nav_delta_usd"]
        )
        delta = (
            left_to_middle["net_log_delta_bps"]
            + middle_to_right["net_log_delta_bps"]
            - left_to_right["net_log_delta_bps"]
        )
        assert abs(delta) <= D("1e-30")
        identical_fills = [r for r in repeat["fills"] if r[0] == end] == [
            r for r in first_only["fills"] if r[0] == end
        ]
        if identical_fills:
            assert left_to_middle["nav_delta_usd"] == 0
        return {
            **result,
            "local_risk_passed": risks,
            "repeat_submitted_distinct": distinct,
            "second_fills_equal_for_fixed_first_package": identical_fills,
            "maximum_prefix_drawdown": {
                arm: max(row["drawdown"] for row in book["daily"])
                for arm, book in books.items()
            },
            "comparisons": {
                "repeat_minus_first_only": left_to_middle,
                "first_only_minus_reference": middle_to_right,
                "repeat_minus_reference": left_to_right,
            },
            "positive_repeat_effect_this_prefix": (
                distinct
                and left_to_middle["nav_delta_usd"] > 0
                and all(risks["group_repeat"].values())
                and all(risks["group_first"].values())
            ),
        }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Сверить замороженный результат побайтно"
    )
    parser.add_argument(
        "--dvn-cash",
        action="store_true",
        help="Повторить с подтвержденным правом Devon",
    )
    args = parser.parse_args()
    body = (
        json.dumps(
            settlement.plain(run(args.dvn_cash)),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    path = HERE / ("result_dvn.json" if args.dvn_cash else "result.json")
    if args.check:
        assert path.read_bytes() == body.encode()
    else:
        with path.open("x") as stream:
            stream.write(body)
    print(sha256(body.encode()).hexdigest())


if __name__ == "__main__":
    main()
