"""Independent P36 ledger: frozen P33 orders, fill replay and fixed-position holding."""

import argparse
import json
from datetime import date
from decimal import ROUND_FLOOR, getcontext
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path

import pandas as pd

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.exact_replay.verify_independent import (
    replay,
)

HERE = Path(__file__).resolve().parent
FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)
getcontext().prec = 50


def holding_book(book, source, arm, marks, events, days, expected):
    point = book["checkpoints"]["2021-04-01"]
    positions = {k: D(v) for k, v in point["positions"].items()}
    cash = D(point["settled_cash_usd"])
    pending = {
        d: sum((D(r["net_sale_receivable_usd"]) for r in rows), D(0))
        for d, rows in book["sale_proceeds_by_release"].items()
        if d > "2021-04-01"
    }
    claims = {
        (r["security_id"], r["ex_date"], r["payable_on"]): D(r["receivable_usd"])
        for r in source["ending_dividend_claims"][arm]
    }
    assert sum(pending.values(), D(0)) == D(point["unsettled_sales_usd"]) and sum(
        claims.values(), D(0)
    ) == D(point["dividend_receivables_usd"])
    daily = []
    flows = []
    peak = D(0)
    drawdown = D(0)
    stop = None
    for day in days:
        dt = date.fromisoformat(day)
        if day > "2021-04-01":
            for symbol, event in sorted(events.get(dt, {}).items()):
                if symbol not in positions:
                    continue
                if (
                    event.cash_failure
                    or event.basis_failure
                    or event.event_type != "dividends"
                    or D(str(event.split_ratio)) != 1
                    or pd.isna(event.payable_on)
                    or event.event_status
                    not in (
                        "cash_amount_and_payable_supported",
                        "confirmed_nominal_cash_from_issuer",
                        "primary_cash_and_cta_supported_price_basis",
                    )
                ):
                    stop = {
                        "date": day,
                        "security_id": symbol,
                        "held_lots": str(positions[symbol]),
                        "status": event.event_status,
                    }
                    break
                value = D(str(event.cash_usd))
                assert value.is_finite() and value > 0 and event.payable_on.date() >= dt
                key = (symbol, day, str(event.payable_on.date()))
                assert key not in claims
                claims[key] = positions[symbol] * value
                flows.append((day, "dividend", symbol, claims[key]))
            if stop:
                break
            for d in sorted(pending):
                if d <= day:
                    value = pending.pop(d)
                    cash += value
                    flows.append((day, "sale_release", None, value))
            paid = [k for k in claims if k[2] <= day]
            if paid:
                value = sum((claims.pop(k) for k in paid), D(0))
                cash += value
                flows.append((day, "dividend_payment", None, value))
        try:
            marked = sum(
                (
                    q * D(str(marks.at[(day, k), "nominal_close_candidate_usd"]))
                    for k, q in positions.items()
                ),
                D(0),
            )
        except KeyError as exc:
            stop = {"date": day, "reason": "missing_mark", "key": str(exc)}
            break
        unsettled = sum(pending.values(), D(0))
        receivable = sum(claims.values(), D(0))
        nav = cash + unsettled + receivable + marked
        peak = max(peak, nav)
        drawdown = max(drawdown, 1 - nav / peak)
        row = expected["daily"][len(daily)]
        assert row["date"] == day and (
            nav,
            cash,
            unsettled,
            receivable,
            marked,
        ) == tuple(D(row[k]) for k in ("nav_usd", *FIELDS))
        assert positions == {k: D(v) for k, v in row["positions"].items()}
        assert claims == {
            (r["security_id"], str(r["ex_date"]), str(r["payable_on"])): D(
                r["receivable_usd"]
            )
            for r in row["open_claims"]
        }
        assert pending == {
            d: sum((D(r["net_sale_receivable_usd"]) for r in rows), D(0))
            for d, rows in row["unsettled_sales"].items()
        }
        daily.append((day, nav, cash, unsettled, receivable, marked))
    assert len(daily) == len(expected["daily"])
    saved = [
        (
            r["date"],
            r["type"],
            r.get("security_id"),
            D(r["receivable_usd"] if r["type"] == "dividend" else r["amount_usd"]),
        )
        for r in expected["flows"]
    ]
    assert flows == saved
    assert abs(drawdown - D(expected["drawdown"])) < D("1e-38")
    return {
        "daily": daily,
        "flows": flows,
        "stop": stop,
        "claims": claims,
        "drawdown": drawdown,
    }


def archive_check(args):
    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    proto_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(proto_raw)
    assert (
        sha256(proto_raw).hexdigest()
        == "2a945419e67ed40e0bfdaa6ab92d1e0ba09dea1e381c95091a351adb6a06debb"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "f39919be355a8b63a6d3f6fad20336453cb97f730d46fec4ae87ff4d8fb87b32"
    )
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    previous = json.loads((HERE.parent / "exact_replay/result.json").read_bytes())
    p33 = json.loads((HERE.parent / "short_horizon_selection/result.json").read_bytes())
    verified = json.loads(
        (HERE.parent / "short_horizon_selection/independent_result.json").read_bytes()
    )
    state = protocol["state"]
    day = state["signal"]
    end = state["scheduled_execution"]
    selected = verified["states"][day]["selected"]
    source_selected = p33["states"][day]["summary"]["selected"]
    ids = selected["ids"]
    assert ids == p33["states"][day]["ids"] and ids == sorted(set(ids))
    for field in ("candidate_lots", "control_lots", "total_cents"):
        assert selected[field] == source_selected[field]
    assert selected["robust"] and selected["annual_failing_masks"] == ["small_capacity"]
    old = previous["books"]["group_first"]
    marks = {k: D(v) for k, v in old["decisions"][day]["signal_marks_usd"].items()}
    fee = D(".0003")
    frozen = {}
    for label, side in [("candidate", "candidate"), ("matched_control", "control")]:
        qty = selected[side + "_lots"]
        assert len(qty) == len(ids)
        nominal = sum((D(q) * marks[k] for k, q in zip(ids, qty, strict=True)), D(0))
        reserve = sum(
            (
                D(q)
                * (marks[k] * D("1.05")).quantize(D(".01"), rounding=ROUND_FLOOR)
                * (1 + fee)
                for k, q in zip(ids, qty, strict=True)
            ),
            D(0),
        )
        assert nominal == D(state["common_buy_nominal_usd"]) == D(
            "360.97"
        ) and reserve == D(state["common_buy_reserve_usd"]) == D("379.063685") <= D(
            state["settled_cash_usd"]
        )
        frozen[label] = {
            k: (D(q), (marks[k] * D("1.05")).quantize(D(".01"), rounding=ROUND_FLOOR))
            for k, q in zip(ids, qty, strict=True)
            if q
        }
    assert frozen["candidate"] != frozen["matched_control"]
    parent, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(parent, accepted, pairs)
    mkt, events = tape[:2]
    raw_att = events[date(2021, 4, 8)]["CUSIP.00206R102"]
    assert (
        raw_att.event_status == "primary_cash_and_cta_supported_price_basis"
        and D(str(raw_att.cash_usd)) == D(".52")
        and str(raw_att.payable_on.date()) == "2021-05-03"
        and not raw_att.cash_failure
        and not raw_att.basis_failure
    )
    status = result["status"]
    batch = result["replay"]
    books = batch["books"]
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": result["protocol_sha256"],
        "status": status,
        "execution": {},
        "holding": None,
        "scope": "independent monetary arithmetic on shared conditional tape; gate status taken from result",
    }
    if batch["status"] != "complete":
        assert (
            status == "blocked_ledger"
            and result["holding"] is None
            and result["execution_contrasts"] is None
        )
        out["scope"] += "; execution replay blocked"
        payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
        path = HERE / "independent_result.json"
        if args.check:
            assert path.read_bytes() == payload
            print("independent P36 receipt matches")
        else:
            path.write_bytes(payload)
            print(payload.decode(), end="")
        return
    assert books["reference"] == previous["books"]["reference"]
    replayed = {}
    mappings = {
        "candidate": (batch, "group_repeat"),
        "matched_control": (batch, "group_first"),
        "original_second": (previous, "group_first"),
    }
    for name, (source, arm) in mappings.items():
        book = source["books"][arm]
        data = replay(book, tape, True)
        replayed[name] = (source, arm, book, data)
        assert (
            book["daily"][:-1] == old["daily"][:-1]
            and book["checkpoints"][day] == old["checkpoints"][day]
        )
        assert [r for r in book["fills"] if r[0] < end] == [
            r for r in old["fills"] if r[0] < end
        ] and book["execution"]["2021-02-26"] == old["execution"]["2021-02-26"]
        last = data["daily"][-1]
        out["execution"][name] = {
            "nav_usd": str(last[1]),
            "cash_usd": str(last[2]),
            "pending_sales_usd": str(last[3]),
            "receivables_usd": str(last[4]),
            "marked_usd": str(last[5]),
        }
        reported = result["execution"][name]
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
            rows == reported["orders"]
            and book["execution"][day]["status_counts"] == reported["status_counts"]
        )
        out["execution"][name].update(
            {
                "buys_usd": str(bought),
                "sales_usd": str(sold),
                "fees_usd": str(fees),
                "status_counts": reported["status_counts"],
            }
        )
    if status in ("gate_fallback", "posttrade_risk_failed"):
        assert result["holding"] is None and result["execution_contrasts"] is None
    else:
        assert status in ("complete", "blocked_input") and result["holding"] is not None
        assert len(result["gate_attempts"]) == 2 and {
            r["package"] for r in result["gate_attempts"]
        } == {"candidate", "control"}
        assert all(
            r["status"] == "group" and r["candidate_callback_count"] == 1
            for r in result["gate_attempts"]
        )
        assert all(
            batch["local_risk_passed"][arm][signal]
            for arm in ("group_repeat", "group_first")
            for signal in ("2021-02-26", day)
        )
        candfills = [r for r in replayed["candidate"][3]["fills"] if r[0] == end]
        ctrlfills = [r for r in replayed["matched_control"][3]["fills"] if r[0] == end]
        assert (candfills != ctrlfills) == result["distinct_fills"]
        for name in ("candidate", "matched_control"):
            rows = replayed[name][2]["execution"][day]["orders"]
            actual = {
                r["security_id"]: (D(r["lots"]), D(r["limit_usd"]))
                for r in rows
                if D(r["lots"]) > 0
            }
            assert actual == frozen[name]
        sessions = pd.read_csv(
            Path.cwd() / "data/release_v1/market_inputs/sessions.csv"
        )["session_date"].tolist()
        i = sessions.index(end)
        j = sessions.index(state["terminal_signal"])
        days = sessions[i : j + 1]
        assert len(days) == 21
        holding = result["holding"]
        records = {}
        for name, (source, arm, book, _) in replayed.items():
            expected = {
                "daily": holding["daily"][name],
                "flows": holding["cash_and_corporate_actions"][name],
                "drawdown": holding["maximum_observed_drawdown_since_initial"][name],
            }
            keep = days[: len(expected["daily"])]
            computed = holding_book(book, source, arm, mkt, events, keep, expected)
            records[name] = computed
            if status == "complete":
                assert computed["stop"] is None and len(computed["daily"]) == 21
                if "CUSIP.00206R102" in book["checkpoints"][end]["positions"]:
                    assert computed["claims"][
                        "CUSIP.00206R102", "2021-04-08", "2021-05-03"
                    ] == D(".52") * D(
                        book["checkpoints"][end]["positions"]["CUSIP.00206R102"]
                    )
        out["holding"] = {
            "last_common_date": holding["common_prefix_end"],
            "branches": {},
            "contrasts": {},
        }
        for name, computed in records.items():
            last = computed["daily"][-1]
            out["holding"]["branches"][name] = {
                "nav_usd": str(last[1]),
                "cash_usd": str(last[2]),
                "pending_sales_usd": str(last[3]),
                "receivables_usd": str(last[4]),
                "marked_usd": str(last[5]),
                "max_drawdown": str(computed["drawdown"]),
            }
        for a, b in [
            ("candidate", "matched_control"),
            ("candidate", "original_second"),
            ("matched_control", "original_second"),
        ]:
            key = a + "_minus_" + b
            left, right = records[a]["daily"], records[b]["daily"]
            a0, a1 = left[0], left[-1]
            b0, b1 = right[0], right[-1]
            initial = a0[1] - b0[1]
            last = a1[1] - b1[1]
            parts = {
                k: a1[i] - b1[i] for i, k in zip((2, 3, 4, 5), FIELDS, strict=True)
            }
            changes = {
                k: parts[k] - (a0[i] - b0[i])
                for i, k in zip((2, 3, 4, 5), FIELDS, strict=True)
            }
            expected = holding["contrasts"][key]
            assert (initial, last, last - initial) == tuple(
                D(expected[k])
                for k in (
                    "initial_nav_delta_usd",
                    "last_common_nav_delta_usd",
                    "delta_change_after_initial_usd",
                )
            )
            assert parts == {
                k: D(v) for k, v in expected["component_deltas_usd"].items()
            } and changes == {
                k: D(v)
                for k, v in expected["component_changes_after_initial_usd"].items()
            }
            assert (
                sum(parts.values(), D(0)) == last
                and sum(changes.values(), D(0)) == last - initial
            )
            execution = result["execution_contrasts"][key]
            assert initial == D(execution["nav_delta_usd"]) and {
                k: a0[i] - b0[i] for i, k in zip((2, 3, 4, 5), FIELDS, strict=True)
            } == {k: D(v) for k, v in execution["nav_components_delta_usd"].items()}
            out["holding"]["contrasts"][key] = {
                "initial_usd": str(initial),
                "last_usd": str(last),
                "components_usd": {k: str(v) for k, v in parts.items()},
                "changes_usd": {k: str(v) for k, v in changes.items()},
            }
    if status == "complete":
        primary = D(
            out["holding"]["contrasts"]["candidate_minus_matched_control"]["last_usd"]
        )
        assert result["candidate_positive_at_terminal"] == (
            primary > 0 and result["distinct_fills"]
        )
        buy_diff = D(out["execution"]["candidate"]["buys_usd"]) - D(
            out["execution"]["matched_control"]["buys_usd"]
        )
        assert buy_diff == D("22.55")
        assert (
            D(
                out["holding"]["contrasts"]["candidate_minus_matched_control"][
                    "initial_usd"
                ]
            )
            == -buy_diff * fee
        )
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P36 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    assert D("360.97") * 100 == 36097 and D(".11") + D(".19") == D(".30")
    print("synthetic frozen nominal and Decimal arithmetic passed")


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
