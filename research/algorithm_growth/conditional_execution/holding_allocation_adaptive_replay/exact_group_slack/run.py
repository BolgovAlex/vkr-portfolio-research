"""Перенос части бюджета между группами на втором состоянии P22."""

import json
from argparse import ArgumentParser
from decimal import Decimal as D
from decimal import localcontext
from functools import partial
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from .. import policy
from .. import run as p19
from ..exact_search.run import list_orders
from . import search

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "5d7eb184cab25bebf57f2918336a6ea366083b991a007ec5fa843088d8a13d96"
SOURCE = "exact_replay/result.json"


def load_protocol():
    lock = (HERE / "implementation.json").read_bytes()
    sources = json.loads(lock)
    assert set(sources) == {"protocol.json", "run.py", "search.py"}
    for name, digest in sources.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    source = p19.second.checked_json(
        HERE.parent / SOURCE, protocol["inputs_sha256"][SOURCE]
    )
    independent = p19.second.checked_json(
        HERE.parent / "exact_replay/independent_result.json",
        protocol["inputs_sha256"]["exact_replay/independent_result.json"],
    )
    assert independent["result_sha256"] == protocol["inputs_sha256"][SOURCE]
    return protocol, source, sha256(lock).hexdigest()


def signal_inputs(protocol, source):
    parent, accepted, pairs = p19.load_protocol()
    day = max(pairs)
    state = protocol["state"]
    assert str(day) == state["signal"]
    tape, settings, models, _, config, rule, profile, grid, design, evaluation = (
        p19.inputs(parent, accepted, pairs)
    )
    assert (design[day], evaluation[day]) == (
        state["design_seed"],
        state["independent_start"],
    )
    retries = []
    context = p19.ANNUAL.year.retry_certified_design(
        models[day], rule, config, design[day], retries
    )
    scenarios = p19.verify_draws(design[day], evaluation[day], context, config)
    assert scenarios == source["scenarios"][str(day)]

    book = source["books"]["group_repeat"]
    point = book["checkpoints"][str(day)]
    decision = book["decisions"][str(day)]
    nav, cash = (D(point[key]) for key in ("nav_usd", "settled_cash_usd"))
    held = {key: D(value) for key, value in point["positions"].items()}
    assert (nav, cash, len(held)) == (
        D(state["nav_usd"]),
        D(state["settled_cash_usd"]),
        state["position_count"],
    )
    assert (nav, cash, held) == (
        D(decision["signal_nav_usd"]),
        D(decision["settled_cash_on_signal_usd"]),
        {key: D(value) for key, value in decision["signal_positions"].items()},
    )
    assert nav == cash + sum(
        D(point[key]) for key in p19.CASH_FIELDS if key != "settled_cash_usd"
    )
    prices = {
        key: D(str(value))
        for key, value in tape[2][day]
        .set_index("security_id")
        .close_nominal_candidate_usd.items()
    }
    prices.update(
        {
            key: D(str(tape[0].at[(str(day), key), "nominal_close_candidate_usd"]))
            for key in held
        }
    )
    assert sum(qty * prices[key] for key, qty in held.items()) == D(
        point["marked_positions_usd"]
    )
    assert all(
        prices[key] == D(value) for key, value in decision["signal_marks_usd"].items()
    )
    fee = D(parent["market"]["fee_bps"]) / 10000
    band = D(settings["limit_band"])
    parameters = parent["policy_settings"]
    choose = p19.ANNUAL.bounded_orders(
        profile,
        config,
        {evaluation[day]: day},
        D(parameters["target_equity_cap"]),
        grid,
    )
    native = choose(
        context,
        profile,
        config,
        "equal",
        held,
        prices,
        nav,
        cash,
        fee,
        band,
        grid,
        evaluation[day],
    )
    assert (
        p19.settlement.plain(p19.order_summary(native[1], prices, fee))
        == decision["native_order_summary"]
    )
    args = (
        p19.GATE,
        context,
        profile,
        config,
        held,
        prices,
        nav,
        cash,
        fee,
        band,
        evaluation[day],
        native,
    )
    return args, parameters, scenarios, retries


def run():
    protocol, source, implementation = load_protocol()
    first = min(p19.load_protocol()[2])
    state = protocol["state"]
    book = source["books"]["group_repeat"]
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.multiple(
            p19.GATE,
            ORIGIN=first,
            independent_assess=p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        args, parameters, scenarios, retries = signal_inputs(protocol, source)
        _, prices, nav, cash, fee = args[4:9]
        _, baseline_orders, baseline_audit = policy.decide(*args, False, parameters)
        assert baseline_orders == list_orders(
            book["execution"][state["signal"]]["orders"]
        )
        assert baseline_audit["policy_status"] == "baseline"
        baseline_summary = p19.order_summary(baseline_orders, prices, fee)
        assert baseline_summary["buy_marked_usd"] == D(state["baseline_buy_marked_usd"])
        assert baseline_summary["buy_reserve_at_limits_usd"] == D(
            state["baseline_buy_reserve_usd"]
        )
        with patch.multiple(
            p19.group,
            group_mixtures=search.group_mixtures,
            choose_pairs=partial(search.choose_pairs, cash_limit=cash),
        ):
            _, orders, audit = policy.decide(*args, True, parameters)
        proposed = audit["policy_status"] == "group"
        assert proposed == (orders != baseline_orders)
        report = audit.get("policy_group_selection")
        if report is None:
            assert not proposed
            report = {
                "status": "technical_fallback",
                "enumeration_complete": False,
                "reason": audit["policy_reason"],
            }
        summary = p19.order_summary(orders, prices, fee)
        assert summary["buy_marked_usd"] == baseline_summary["buy_marked_usd"]
        assert summary["buy_reserve_at_limits_usd"] <= cash
        assert [order for order in orders if order[1] < 0] == [
            order for order in baseline_orders if order[1] < 0
        ]
        return {
            "protocol_sha256": PROTOCOL_SHA256,
            "implementation_sha256": implementation,
            "signal": state["signal"],
            "scenarios": scenarios,
            "retries": retries,
            "nav_usd": nav,
            "settled_cash_usd": cash,
            "native_orders": args[-1][1],
            "baseline_orders": baseline_orders,
            "result_orders": orders,
            "baseline_order_summary": baseline_summary,
            "result_order_summary": summary,
            "policy_status": audit["policy_status"],
            "policy_reason": audit["policy_reason"],
            "group_slack": report,
            "distinct_package_passed_full_book_m05": proposed,
            "returned_book_risk": audit["independent_candidate_before_fallback"],
            "baseline_risk": baseline_audit["independent_candidate_before_fallback"],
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
        assert body == path.read_bytes()
    else:
        with path.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()
