"""Фактический payoff покупок и счетное выравнивание номинала."""

import json
from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from inspect import getfile
from pathlib import Path

from ...holding_allocation_group_budget_cash_price_sensitivity import run as p18
from .. import run as p19
from ..hold_matched_positions import run as p31

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "4e67310fbb7574407da716eddb0b8344b3d74177d11bc91678a52131b027001a"
BRANCHES = ("candidate", "matched_control")
SIGNAL = "2021-03-31"
FEE = F(3, 10000)


def verify_inputs(*, require_implementation):
    path = HERE / "implementation.json"
    body = path.read_bytes() if path.exists() else None
    if body is None:
        assert not require_implementation
    else:
        lock = json.loads(body)
        assert set(lock) == {"protocol.json", "run.py"}
        for name, digest in lock.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    p19.settlement.checked_bytes(
        Path(getfile(p31)), protocol["inputs_sha256"]["hold_matched_positions/run.py"]
    )
    p19.settlement.checked_bytes(
        Path(getfile(p18)).resolve(),
        protocol["inputs_sha256"][
            "../holding_allocation_group_budget_cash_price_sensitivity/run.py"
        ],
    )
    for directory in ("supported_cash_hold", "short_horizon_replay"):
        independent = p19.second.checked_json(
            HERE.parent / directory / "independent_result.json",
            protocol["inputs_sha256"][f"{directory}/independent_result.json"],
        )
        assert independent["status"] == "complete"
        assert (
            independent["result_sha256"]
            == protocol["inputs_sha256"][f"{directory}/result.json"]
        )
    assert protocol["state"] == {"execution": "2021-04-01", "terminal": "2021-04-30"}
    assert [case["name"] for case in protocol["cases"]] == ["P29_P31a", "P36"]
    return protocol, None if body is None else sha256(body).hexdigest()


def check_pretrade(replay, day):
    left, right = (replay["books"][arm] for arm in ("group_repeat", "group_first"))
    a, b = (book["checkpoints"][day] for book in (left, right))
    for key in ("nav_usd", *p19.CASH_FIELDS):
        assert F(a[key]) == F(b[key])
    assert {name: F(q) for name, q in a["positions"].items()} == {
        name: F(q) for name, q in b["positions"].items()
    }
    for book, point in ((left, a), (right, b)):
        decision = book["decisions"][day]
        assert F(decision["signal_nav_usd"]) == F(point["nav_usd"])
        assert F(decision["settled_cash_on_signal_usd"]) == F(point["settled_cash_usd"])
        assert {name: F(q) for name, q in decision["signal_positions"].items()} == {
            name: F(q) for name, q in point["positions"].items()
        }
    marks_a, marks_b = (
        book["decisions"][day]["signal_marks_usd"] for book in (left, right)
    )
    assert all(F(marks_a[name]) == F(marks_b[name]) for name in a["positions"])
    return {"same_nav_and_cash_components": True, "same_positions": True}


def order_key(row):
    if row["status"] == "filled":
        assert (
            F(row["fee_usd"]) == abs(F(row["lots"])) * F(row["modeled_close_usd"]) * FEE
        )
    return (
        row["security_id"],
        F(row["lots"]),
        F(row["limit_usd"]),
        row["status"],
        F(row["modeled_close_usd"]),
        F(row["fee_usd"]),
    )


def executed_buys(batch):
    quantities, notional, fees = defaultdict(F), F(0), F(0)
    filled_rows = []
    for row in batch["orders"]:
        q = F(row["lots"])
        assert q != 0 and row["status"] in ("filled", "outside_presubmitted_limit")
        if row["status"] != "filled" or q < 0:
            continue
        px, fee = F(row["modeled_close_usd"]), F(row["fee_usd"])
        assert px > 0 and fee == q * px * FEE
        quantities[row["security_id"]] += q
        notional += q * px
        fees += fee
        filled_rows.append(
            {
                "security_id": row["security_id"],
                "lots": str(q),
                "price_usd": str(px),
                "fee_usd": str(fee),
            }
        )
    assert notional > 0 and filled_rows
    return dict(quantities), notional, fees, filled_rows


def cohort(start_lots, flows, terminal_point, marks, execution, terminal):
    quantities = dict(start_lots)
    initial = dict(start_lots)
    accrued = defaultdict(F)
    common_rights = defaultdict(F)
    last_date = execution
    seen = set()
    events = []
    for event in flows:
        day, kind = event["date"], event["type"]
        assert execution < day <= terminal and day >= last_date
        last_date = day
        if kind in ("sale_release", "dividend_payment"):
            # Денежное погашение уже начисленного права не является новым доходом
            continue
        if kind not in ("split", "dividend"):
            raise ValueError(f"Неподдержанное событие {kind}")
        name = event["security_id"]
        key = (day, name, kind)
        assert key not in seen
        seen.add(key)
        total_open = F(event["opening_lots"])
        cohort_open = quantities.get(name, F(0))
        assert total_open >= cohort_open >= 0
        if kind == "split":
            ratio = F(event["ratio"])
            assert ratio > 0 and F(event["new_lots"]) == total_open * ratio
            if cohort_open:
                quantities[name] = cohort_open * ratio
        else:
            per_share = F(event["cash_per_share_usd"])
            assert (
                per_share >= 0 and F(event["receivable_usd"]) == total_open * per_share
            )
            accrued[name] += cohort_open * per_share
            common_amount = (total_open - cohort_open) * per_share
            if common_amount:
                common_rights[key] += common_amount
        events.append(
            {
                "date": day,
                "type": kind,
                "security_id": name,
                "cohort_opening_lots": str(cohort_open),
            }
        )
    expected_total = {name: F(q) for name, q in terminal_point["positions"].items()}
    assert all(
        0 <= q <= expected_total.get(name, F(0)) for name, q in quantities.items()
    )
    common_positions = {
        name: q - quantities.get(name, F(0))
        for name, q in expected_total.items()
        if q - quantities.get(name, F(0))
    }
    values, detail = F(0), []
    for name in sorted(quantities):
        quote = p31.price(marks, terminal, name)
        if quote is None:
            raise ValueError(f"Нет конечной цены {terminal} {name}")
        qty, price = quantities[name], F(quote)
        value = qty * price
        values += value
        detail.append(
            {
                "security_id": name,
                "initial_lots": str(initial[name]),
                "terminal_lots": str(qty),
                "terminal_price_usd": p18.money(price),
                "terminal_value_usd": p18.money(value),
                "accrued_rights_usd": p18.money(accrued[name]),
            }
        )
    return {
        "terminal_value": values,
        "accrued": sum(accrued.values(), F(0)),
        "detail": detail,
        "events": events,
        "common_positions": common_positions,
        "common_rights": dict(common_rights),
    }


def attribute_pair(execution_result, holding_result, marks, state):
    execution, terminal = state["execution"], state["terminal"]
    assert execution_result["status"] == "complete"
    p36 = "holding" in execution_result
    batches = (
        execution_result["execution"] if p36 else execution_result["second_execution"]
    )
    holding = holding_result.get("holding", holding_result)
    assert holding["status"] == "complete" and holding["common_prefix_end"] == terminal
    pretrade = check_pretrade(execution_result["replay"], SIGNAL)
    sales = {
        arm: sorted(
            order_key(row) for row in batches[arm]["orders"] if F(row["lots"]) < 0
        )
        for arm in BRANCHES
    }
    assert sales["candidate"] == sales["matched_control"]
    positions, totals = {}, {}
    for arm in BRANCHES:
        buys, notional, fees, orders = executed_buys(batches[arm])
        point = holding["daily"][arm][-1]
        assert point["date"] == terminal
        tracked = cohort(
            buys,
            holding["cash_and_corporate_actions"][arm],
            point,
            marks,
            execution,
            terminal,
        )
        payoff = tracked["terminal_value"] + tracked["accrued"] - notional - fees
        positions[arm] = tracked
        totals[arm] = {
            "gross_buys_usd": p18.money(notional),
            "buy_fees_usd": p18.money(fees),
            "terminal_value_usd": p18.money(tracked["terminal_value"]),
            "accrued_rights_usd": p18.money(tracked["accrued"]),
            "purchase_payoff_usd": p18.money(payoff),
            "filled_buys": orders,
            "cohort_by_name": tracked["detail"],
            "cohort_events": tracked["events"],
        }
    assert (
        positions["candidate"]["common_positions"]
        == positions["matched_control"]["common_positions"]
    )
    assert (
        positions["candidate"]["common_rights"]
        == positions["matched_control"]["common_rights"]
    )
    va, vb = (F(totals[arm]["purchase_payoff_usd"]["exact"]) for arm in BRANCHES)
    ba, bb = (F(totals[arm]["gross_buys_usd"]["exact"]) for arm in BRANCHES)
    delta = va - vb
    observed = F(
        holding["contrasts"]["candidate_minus_matched_control"][
            "last_common_nav_delta_usd"
        ]
    )
    assert delta == observed
    nav_a, nav_b = (F(holding["daily"][arm][-1]["nav_usd"]) for arm in BRANCHES)
    assert delta == nav_a - nav_b
    common_size = min(ba, bb)
    composition = common_size * (va / ba - vb / bb)
    size_effect = delta - composition
    assert composition + size_effect == delta
    return {
        "pretrade": pretrade,
        "same_sales": True,
        "same_remaining_positions_and_accrued_rights": True,
        "branches": totals,
        "nav_delta_usd": p18.money(delta),
        "common_gross_buy_usd": p18.money(common_size),
        "composition_usd": p18.money(composition),
        "size_effect_usd": p18.money(size_effect),
        "interpretation": "Счетная нормализация по общему валовому номиналу без формирования дробных заявок",
    }


def run():
    protocol, implementation = verify_inputs(require_implementation=True)
    p31_protocol, _, _ = p31.checked_inputs(True)
    marks, _, dates = p31.input_tape(p31_protocol)
    assert (
        str(dates[0]) == protocol["state"]["execution"]
        and str(dates[-1]) == protocol["state"]["terminal"]
    )
    assert len(dates) - 1 == 20
    result = {}
    for case in protocol["cases"]:
        execution = p19.second.checked_json(
            HERE.parent / case["execution_result"],
            protocol["inputs_sha256"][case["execution_result"]],
        )
        holding = p19.second.checked_json(
            HERE.parent / case["holding_result"],
            protocol["inputs_sha256"][case["holding_result"]],
        )
        result[case["name"]] = attribute_pair(
            execution, holding, marks, protocol["state"]
        )
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "cases": result,
        "status": "complete",
        "scope": "Учет двух архивных исходов, без нового исполнения или утверждения причинной доходности стратегии",
    }


def self_test():
    import pandas as pd

    marks = pd.DataFrame(
        {"nominal_close_candidate_usd": [12.0]},
        index=pd.MultiIndex.from_tuples([("2021-04-30", "a")]),
    )
    flows = [
        {
            "type": "dividend",
            "date": "2021-04-05",
            "security_id": "a",
            "opening_lots": "5",
            "cash_per_share_usd": ".5",
            "receivable_usd": "2.5",
        },
        {"type": "dividend_payment", "date": "2021-04-25"},
    ]
    point = {"positions": {"a": "5"}}
    result = cohort({"a": F(2)}, flows, point, marks, "2021-04-01", "2021-04-30")
    assert result["terminal_value"] == 24 and result["accrued"] == 1
    assert result["common_positions"] == {"a": 3} and list(
        result["common_rights"].values()
    ) == [F("1.5")]
    a, b, ba, bb = F(5), F(2), F(100), F(80)
    size = min(ba, bb) * (a / ba - b / bb)
    assert size + ((a - b) - size) == a - b
    print("synthetic: cohort, одно начисление, общее удержание и сумма разложения OK")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.preflight:
        protocol, implementation = verify_inputs(require_implementation=False)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "cases": [row["name"] for row in protocol["cases"]],
                    "implementation_sha256": implementation,
                }
            )
        )
        return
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
