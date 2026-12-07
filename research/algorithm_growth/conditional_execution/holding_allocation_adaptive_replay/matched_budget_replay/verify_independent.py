"""Independent matched-budget ledger replay using the P22 independent accountant."""

import argparse
import json
from decimal import Decimal as D
from decimal import getcontext
from hashlib import sha256
from pathlib import Path

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.exact_replay.verify_independent import (
    replay,
)

getcontext().prec = 50
HERE = Path(__file__).resolve().parent
PROTOCOL = "193396f0878210519d2a028a9214a3d6339ac3914704cd7efa474cdaa248b141"
FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)


def archive_check(args):
    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "9a7f1007380084c673a9dd44ccf95b74ca73678f245280122f2fc4b0361477e2"
    )
    protocol_raw = (HERE / "protocol.json").read_bytes()
    assert sha256(protocol_raw).hexdigest() == result["protocol_sha256"] == PROTOCOL
    protocol = json.loads(protocol_raw)
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    p22 = json.loads((HERE.parent / "exact_replay/result.json").read_bytes())
    p27 = json.loads((HERE.parent / "marked_budget_frontier/result.json").read_bytes())
    p27i = json.loads(
        (HERE.parent / "marked_budget_frontier/independent_result.json").read_bytes()
    )
    state = protocol["state"]
    day = state["signal"]
    end = state["scheduled_execution"]
    selected = p27["states"][day]["diagnostic"]["selected"]
    independent = p27i["states"][day]["selected"]
    assert (
        independent["alternative"] == selected["alternative"]["lots"]
        and independent["control"] == selected["control"]["lots"]
    )
    native = p27["states"][day]["native_orders"]
    buys = sorted((r[0], int(D(r[1])), D(r[2])) for r in native if D(r[1]) > 0)
    old = p22["books"]["group_first"]
    old_decision = old["decisions"][day]
    marks = {k: D(v) for k, v in old_decision["signal_marks_usd"].items()}
    base = {
        r["security_id"]: int(D(r["lots"]))
        for r in old["execution"][day]["orders"]
        if D(r["lots"]) > 0
    }
    maximum = max(D(base.get(k, 0)) * marks[k] for k, _, _ in buys)
    fee = D(".0003")
    frozen = {}
    for label, kind in [("candidate", "alternative"), ("matched_control", "control")]:
        lots = selected[kind]["lots"]
        assert len(lots) == len(buys)
        assert all(
            0 <= q <= min(nativeq, int(maximum // marks[k]))
            for q, (k, nativeq, _) in zip(lots, buys, strict=True)
        )
        value = sum(
            (D(q) * marks[k] for q, (k, _, _) in zip(lots, buys, strict=True)), D(0)
        )
        reserve = sum(
            (
                D(q) * limit * (1 + fee)
                for q, (_, _, limit) in zip(lots, buys, strict=True)
            ),
            D(0),
        )
        assert value == D(state["common_buy_nominal_usd"]) == D("361.51")
        assert (
            reserve
            == D(state["common_buy_reserve_usd"])
            == D("379.633856")
            <= D(state["settled_cash_usd"])
        )
        frozen[label] = {
            k: (D(q), lim) for q, (k, _, lim) in zip(lots, buys, strict=True) if q
        }
    assert frozen["candidate"] != frozen["matched_control"]
    parent, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(parent, accepted, pairs)
    dvn = tape[1][__import__("datetime").date(2021, 3, 12)]["CUSIP.25179M103"]
    assert (
        dvn.cash_failure
        and D(str(dvn.cash_usd)) == 0
        and D(".11") + D(".19") == D(".30")
    )
    batch = result.get("replay", None)
    assert batch is not None
    books = batch["books"]
    assert books["reference"] == p22["books"]["reference"]
    replayed = {}
    for label, book in [
        ("candidate", books["group_repeat"]),
        ("matched_control", books["group_first"]),
        ("original_second", old),
    ]:
        independent_book = replay(book, tape, True)
        replayed[label] = independent_book
        assert (
            book["daily"][:-1] == old["daily"][:-1]
            and book["checkpoints"][day] == old["checkpoints"][day]
        )
        assert [r for r in book["fills"] if r[0] < end] == [
            r for r in old["fills"] if r[0] < end
        ]
        assert book["execution"]["2021-02-26"] == old["execution"]["2021-02-26"]
    status = result["status"]
    assert status in ("complete", "gate_fallback", "blocked_ledger")
    output = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": PROTOCOL,
        "status": status,
        "scope": "independent Decimal replay of saved orders on shared P22 source tape; no independent candidate gate or policy verification",
        "branches": {},
        "comparisons": None,
    }
    for label, book in [
        ("candidate", books["group_repeat"]),
        ("matched_control", books["group_first"]),
        ("original_second", old),
    ]:
        data = replayed[label]
        last = data["daily"][-1]
        output["branches"][label] = {
            "last_date": last[0],
            "nav_usd": str(last[1]),
            "cash_usd": str(last[2]),
            "pending_sales_usd": str(last[3]),
            "dividend_receivables_usd": str(last[4]),
            "marked_positions_usd": str(last[5]),
            "fees_usd": str(data["fees"]),
            "refusals": data["refusals"],
            "stop": data["stop"],
        }
    if status == "complete":
        attempts = {r["package"]: r for r in result["gate_attempts"]}
        assert set(attempts) == {"alternative", "control"} and all(
            r["status"] == "group" and r["candidate_callback_count"] == 1
            for r in attempts.values()
        )
        for label, arm in [
            ("candidate", "group_repeat"),
            ("matched_control", "group_first"),
        ]:
            orders = books[arm]["execution"][day]["orders"]
            actual = {
                r["security_id"]: (D(r["lots"]), D(r["limit_usd"]))
                for r in orders
                if D(r["lots"]) > 0
            }
            assert actual == frozen[label]
            sales = [
                (r["security_id"], D(r["lots"]), D(r["limit_usd"]))
                for r in orders
                if D(r["lots"]) < 0
            ]
            native_sales = [(r[0], D(r[1]), D(r[2])) for r in native if D(r[1]) < 0]
            assert sales == native_sales
        for label, book in (
            ("candidate", books["group_repeat"]),
            ("matched_control", books["group_first"]),
            ("original_second", old),
        ):
            reported = result["second_execution"][label]
            rows = book["execution"][day]["orders"]
            filled = [r for r in rows if r["status"] == "filled"]
            bought = sum(
                (
                    D(r["lots"]) * D(r["modeled_close_usd"])
                    for r in filled
                    if D(r["lots"]) > 0
                ),
                D(0),
            )
            sold = sum(
                (
                    -D(r["lots"]) * D(r["modeled_close_usd"])
                    for r in filled
                    if D(r["lots"]) < 0
                ),
                D(0),
            )
            fees = sum((D(r["fee_usd"]) for r in filled), D(0))
            assert (bought, sold, fees) == tuple(
                D(reported[k])
                for k in (
                    "gross_filled_buys_usd",
                    "gross_filled_sales_usd",
                    "filled_fees_usd",
                )
            )
            assert (
                reported["orders"] == rows
                and reported["status_counts"] == book["execution"][day]["status_counts"]
            )
            output["branches"][label].update(
                {
                    "second_filled_buys_usd": str(bought),
                    "second_filled_sales_usd": str(sold),
                    "second_fees_usd": str(fees),
                    "second_status_counts": reported["status_counts"],
                }
            )
        pairs = {
            "candidate_minus_matched_control": ("candidate", "matched_control"),
            "candidate_minus_original_second": ("candidate", "original_second"),
            "matched_control_minus_original_second": (
                "matched_control",
                "original_second",
            ),
        }
        output["comparisons"] = {}
        for label, (a, b) in pairs.items():
            aa, bb = replayed[a], replayed[b]
            av, bv = aa["daily"][-1], bb["daily"][-1]
            record = result["matched_comparison"][label]
            delta = av[1] - bv[1]
            parts = {
                k: av[i] - bv[i] for i, k in zip((2, 3, 4, 5), FIELDS, strict=True)
            }
            assert sum(parts.values(), D(0)) == delta == D(record["nav_delta_usd"])
            assert parts == {
                k: D(v) for k, v in record["nav_components_delta_usd"].items()
            }
            loggap = (av[1].ln() - bv[1].ln()) * D(10000)
            assert abs(loggap - D(record["net_log_delta_bps"])) < D("1e-30")
            assert (aa["positions"] == bb["positions"]) == record[
                "terminal_positions_equal"
            ]
            output["comparisons"][label] = {
                "nav_delta_usd": str(delta),
                "net_log_delta_bps": str(loggap),
                "components_usd": {k: str(v) for k, v in parts.items()},
            }
        assert D(
            output["comparisons"]["candidate_minus_matched_control"]["nav_delta_usd"]
        ) + D(
            output["comparisons"]["matched_control_minus_original_second"][
                "nav_delta_usd"
            ]
        ) == D(
            output["comparisons"]["candidate_minus_original_second"]["nav_delta_usd"]
        )
        candidate, control = (
            output["branches"]["candidate"],
            output["branches"]["matched_control"],
        )
        buy_difference = D(candidate["second_filled_buys_usd"]) - D(
            control["second_filled_buys_usd"]
        )
        assert buy_difference == D("0.79")
        assert D(candidate["second_filled_sales_usd"]) == D(
            control["second_filled_sales_usd"]
        )
        assert (
            D(candidate["second_fees_usd"]) - D(control["second_fees_usd"])
            == buy_difference * fee
        )
        assert (
            D(output["comparisons"]["candidate_minus_matched_control"]["nav_delta_usd"])
            == -buy_difference * fee
        )
        output["distinct_submitted"] = frozen["candidate"] != frozen["matched_control"]
        output["distinct_filled"] = [
            r for r in replayed["candidate"]["fills"] if r[0] == end
        ] != [r for r in replayed["matched_control"]["fills"] if r[0] == end]
    else:
        assert result["matched_comparison"] is None
    payload = (json.dumps(output, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P29 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    assert D("361.51") * 100 == 36151 and D("0.11") + D("0.19") == D("0.30")
    print("synthetic exact arithmetic passed")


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
        parser.error("frozen result SHA and GO required")
    archive_check(args)


if __name__ == "__main__":
    main()
