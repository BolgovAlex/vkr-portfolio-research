"""Сравнение составов при небольшом недоборе исходного номинала."""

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
from ..exact_group_slack import run as p25
from ..exact_search.run import list_orders
from ..exact_transfer import run as p23
from . import search

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "af4d01c5df35e0d227d38c45def73e53e22926338e01a779b5442b1d82c1f4ec"


def load_protocol():
    lock = (HERE / "implementation.json").read_bytes()
    hashes = json.loads(lock)
    assert set(hashes) == {"protocol.json", "run.py", "search.py"}
    for name, digest in hashes.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    return protocol, sha256(lock).hexdigest()


def inputs_for_state(state, source):
    """Подать тот же разрешенный календарь, который дал исходную книгу."""
    if state["calendar"] == "p19":
        loaded = p19.load_protocol()
    else:
        assert state["calendar"] == "p23"
        _, parent, accepted, pairs, _, _ = p23.prepare()
        loaded = parent, accepted, pairs
    with (
        patch.object(p19, "load_protocol", return_value=loaded),
        patch.object(p19.GATE, "ORIGIN", min(loaded[2])),
    ):
        args, parameters, scenarios, retries = p25.signal_inputs(
            {"state": state}, source
        )
    return loaded[2], args, parameters, scenarios, retries


def check_state(state, source):
    assert source["status"] == "complete"
    saved = source["books"]["group_repeat"]
    day = state["signal"]
    known_orders = list_orders(saved["execution"][day]["orders"])
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.object(
            p19.GATE,
            "independent_assess",
            p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        pairs, args, settings, scenarios, retries = inputs_for_state(state, source)
        prices, cash, fee = args[5], args[7], args[8]
        assert cash == D(state["settled_cash_usd"])
        native = args[-1][1]
        with patch.object(p19.GATE, "ORIGIN", min(pairs)):
            _, original, baseline_audit = policy.decide(*args, False, settings)
            assert (
                original == known_orders
                and baseline_audit["policy_status"] == "baseline"
            )
            baseline = p19.order_summary(original, prices, fee)
            assert baseline["buy_marked_usd"] == D(state["baseline_buy_marked_usd"])
            assert baseline["buy_reserve_at_limits_usd"] == D(
                state["baseline_buy_reserve_usd"]
            )
            with patch.multiple(
                p19.group,
                group_mixtures=search.group_mixtures,
                choose_pairs=partial(search.choose_pairs, cash_limit=cash),
            ):
                _, orders, audit = policy.decide(*args, True, settings)
        assert orders == original and audit["policy_status"] == "baseline"
        diagnostic = audit.get("policy_group_selection")
        if diagnostic is None:
            diagnostic = {
                "status": "technical_fallback",
                "complete": False,
                "reason": audit["policy_reason"],
            }
        return {
            "signal": day,
            "scenarios": scenarios,
            "solver_retries": retries,
            "cash_usd": cash,
            "baseline": baseline,
            "native_orders": native,
            "baseline_orders": original,
            "returned_orders_equal_baseline": True,
            "diagnostic": diagnostic,
        }


def run():
    protocol, implementation = load_protocol()
    states = {}
    for state in protocol["states"]:
        name = state["source_result"]
        source = p19.second.checked_json(
            HERE.parent / name, protocol["inputs_sha256"][name]
        )
        states[state["signal"]] = check_state(state, source)
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "status": "complete"
        if all(row["diagnostic"]["complete"] for row in states.values())
        else "incomplete",
        "states": states,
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
