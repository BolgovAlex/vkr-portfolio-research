"""Повтор выбора P21 на первом сигнале P19, до исполнения."""

import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from .. import policy
from .. import run as p19
from . import search

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "e0bce40417b334a1b8705839d6188317469cdcc1c680305a5332cb542a56d23d"


def load_protocol():
    implementation = json.loads((HERE / "implementation.json").read_bytes())
    assert set(implementation) == {"protocol.json", "run.py", "search.py"}
    for name, digest in implementation.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for relative, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / relative, digest)
    return protocol


def signal_inputs(protocol):
    """Восстановить входы M05 на выбранном сигнале, без новых заявок."""
    parent, accepted, pairs = p19.load_protocol()
    day = min(pairs)
    assert str(day) == protocol["signal"]
    (
        tape,
        settings,
        models,
        _rights,
        config,
        rule,
        profile,
        grid,
        design,
        evaluation,
    ) = p19.inputs(parent, accepted, pairs)
    assert (design[day], evaluation[day]) == (
        protocol["design_seed"],
        protocol["independent_start"],
    )
    retries = []
    context = p19.ANNUAL.year.retry_certified_design(
        models[day], rule, config, design[day], retries
    )
    scenarios = p19.verify_draws(design[day], evaluation[day], context, config)
    prices = {
        key: D(str(value))
        for key, value in tape[2][day]
        .set_index("security_id")
        .close_nominal_candidate_usd.items()
    }
    nav = D(protocol["cash_and_nav_usd"])
    held = {key: D(value) for key, value in protocol["positions"].items()}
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
        nav,
        fee,
        band,
        grid,
        evaluation[day],
    )
    args = (
        p19.GATE,
        context,
        profile,
        config,
        held,
        prices,
        nav,
        nav,
        fee,
        band,
        evaluation[day],
        native,
    )
    return args, parameters, scenarios, retries


def list_orders(records):
    return [
        (row["security_id"], D(row["lots"]), D(row["limit_usd"])) for row in records
    ]


def run():
    protocol = load_protocol()
    day = date.fromisoformat(protocol["signal"])
    reference = json.loads((HERE.parent / "result.json").read_bytes())
    feasibility = json.loads((HERE.parent / "feasibility/result.json").read_bytes())
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.multiple(
            p19.GATE,
            ORIGIN=day,
            independent_assess=p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        args, parameters, scenarios, retries = signal_inputs(protocol)
        assert scenarios == reference["scenarios"][str(day)] == feasibility["scenario"]
        held, prices, nav, cash, fee = args[4:9]
        assert not held and cash == nav
        native = args[-1]
        assert len(native[1]) == feasibility["native_orders"]
        _, baseline_orders, baseline_audit = policy.decide(*args, False, parameters)
        expected = list_orders(
            reference["books"]["reference"]["execution"][str(day)]["orders"]
        )
        assert (
            baseline_orders == expected
            and baseline_audit["policy_status"] == "baseline"
        )
        assert len(baseline_orders) == feasibility["baseline_orders"]

        def verified_group(data, tag, covariance, design):
            prior = feasibility["groups"][tag]
            indices = sorted(data.groups[tag], key=data.names.__getitem__)
            assert data.budgets[tag] * 100 == prior["marked_budget_cents"]
            assert [
                {
                    "security_id": data.names[i],
                    "mark_cents": int(data.marks[i] * 100),
                    "limit_usd": str(data.limits[i]),
                    "native_lots": data.original[i],
                    "baseline_lots": data.baseline[i],
                    "cap_lots": data.lot_caps[i],
                }
                for i in indices
            ] == prior["inputs"]
            return search.group_mixtures(data, tag, covariance, design)

        with patch.multiple(
            p19.group,
            group_mixtures=verified_group,
            choose_pairs=search.choose_pairs,
        ):
            weights, orders, audit = policy.decide(*args, True, parameters)
        receipt = audit.get("policy_group_selection")
        assert receipt is not None, audit["policy_reason"]
        for tag in p19.group.GROUPS:
            counts = receipt["groups"][tag]
            if counts["status"] == "complete":
                assert counts["enumerated"] == int(
                    feasibility["groups"][tag]["exact_vector_count"]
                )
        chosen = audit["policy_status"] == "group"
        assert chosen == (orders != baseline_orders)

        return {
            "protocol_sha256": PROTOCOL_SHA256,
            "implementation_sha256": sha256(
                (HERE / "implementation.json").read_bytes()
            ).hexdigest(),
            "signal": str(day),
            "scenarios": scenarios,
            "solver_retries": retries,
            "enumeration": receipt,
            "selected_distinct_packet_passed_full_book_m05": chosen,
            "submitted_group_status": audit["policy_status"],
            "submitted_group_reason": audit["policy_reason"],
            "baseline_order_summary": p19.order_summary(baseline_orders, prices, fee),
            "result_order_summary": p19.order_summary(orders, prices, fee),
            "baseline_orders": baseline_orders,
            "result_orders": orders,
            "result_weights": weights,
            "result_design_states": audit["submitted_design_states"],
            "result_evaluation_states": audit["independent_candidate_before_fallback"],
            "baseline_design_states": baseline_audit["submitted_design_states"],
            "baseline_evaluation_states": baseline_audit[
                "independent_candidate_before_fallback"
            ],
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
