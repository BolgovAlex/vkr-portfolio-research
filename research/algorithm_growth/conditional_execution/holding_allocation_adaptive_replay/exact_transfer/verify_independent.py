"""Independent Decimal cash replay of P23 saved orders on original event tape."""

import argparse
import csv
import json
from collections import Counter
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from decimal import getcontext
from hashlib import sha256
from pathlib import Path

import pandas as pd

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)

getcontext().prec = 50
HERE = Path(__file__).resolve().parent
PROTOCOL = "3968ae6bbd1e47a0a48a0e6f3eaef87d4acd9a009cb5f5484bb23ad6be8c4646"
DVN = date(2021, 3, 12)
PAY = date(2021, 3, 31)
KEY = "CUSIP.25179M103"
AMOUNT = D(".11") + D(".19")
FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)


def replay(book, tape, amended):
    assert not amended
    (marks, events, _, clocks, release, _, halts, traded, *_) = tape
    positions = {}
    cash = D(100000)
    pending = {}
    claims = {}
    fills = []
    issued = []
    daily = []
    states = {}
    refusals = Counter()
    sales = {}
    paid = fees = notional = D(0)
    paid_count = 0
    peak = cash
    maxdd = D(0)
    payment = []
    stop = None
    batches = {
        date.fromisoformat(v["scheduled_close"]): v for v in book["execution"].values()
    }
    for day in sorted(clocks):
        cash += pending.pop(day, D(0))
        for symbol, event in sorted(events.get(day, {}).items()):
            if symbol not in positions:
                continue
            if day == DVN and symbol == KEY and amended:
                assert event.cash_failure and pd.isna(event.payable_on)
                value = AMOUNT
                due = PAY
            elif event.cash_failure or event.basis_failure:
                stop = {
                    "day": str(day),
                    "key": symbol,
                    "reason": event.event_status,
                    "held_units": str(positions[symbol]),
                }
                break
            else:
                assert (
                    event.split_ratio == 1
                    and event.event_type == "dividends"
                    and (
                        event.event_status
                        in (
                            "cash_amount_and_payable_supported",
                            "confirmed_nominal_cash_from_issuer",
                        )
                    )
                ), (day, symbol, event)
                value = D(str(event.cash_usd))
                due = event.payable_on.date()
            claims[f"{symbol}:{day}"] = (due, positions[symbol] * value)
            issued.append(
                (
                    str(day),
                    symbol,
                    positions[symbol],
                    value,
                    str(due),
                    event.event_status,
                )
            )
        if stop:
            break
        for claim, (due, value) in list(claims.items()):
            if due <= day:
                cash += value
                paid += value
                paid_count += 1
                if claim == f"{KEY}:{DVN}":
                    payment.append((str(day), str(value)))
                del claims[claim]
        if day in batches:
            batch = batches[day]
            counts = Counter()
            assert len({r["security_id"] for r in batch["orders"]}) == len(
                batch["orders"]
            )
            for row in batch["orders"]:
                symbol = row["security_id"]
                qty = D(row["lots"])
                limit = D(row["limit_usd"])
                assert qty and qty == qty.to_integral_value()
                px = D(str(marks.at[(str(day), symbol), "nominal_close_candidate_usd"]))
                assert px == D(row["modeled_close_usd"])
                trade = (day, symbol) in traded
                halt = (day, symbol) in halts
                assert (
                    trade == row["native_trade_access"] and halt == row["source_halt"]
                )
                if halt:
                    status = "source_halt_at_close"
                elif not trade:
                    status = "no_independent_positive_volume_on_session"
                elif qty > 0 and px > limit or (qty < 0 and px < limit):
                    status = "outside_presubmitted_limit"
                elif qty > 0 and cash < qty * px * D("1.0003"):
                    status = "insufficient_settled_cash"
                else:
                    status = "filled"
                assert status == row["status"], (day, symbol, status, row["status"])
                counts[status] += 1
                if status != "filled":
                    assert row["fee_usd"] is None
                    refusals[status] += 1
                    continue
                cost = abs(qty) * px
                commission = cost * D(".0003")
                assert commission == D(row["fee_usd"])
                fees += commission
                notional += cost
                if qty > 0:
                    cash -= cost + commission
                else:
                    assert positions.get(symbol, D(0)) >= -qty
                    available = release[day]
                    value = cost - commission
                    pending[available] = pending.get(available, D(0)) + value
                    sales.setdefault(str(available), []).append(
                        (str(day), symbol, value)
                    )
                positions[symbol] = positions.get(symbol, D(0)) + qty
                if not positions[symbol]:
                    del positions[symbol]
                fills.append((str(day), symbol, qty, px, commission))
            assert dict(counts) == batch["status_counts"]
        receivable = sum((v for (_, v) in claims.values()), D(0))
        unsettled = sum(pending.values(), D(0))
        marked = sum(
            (
                q * D(str(marks.at[(str(day), symbol), "nominal_close_candidate_usd"]))
                for (symbol, q) in positions.items()
            ),
            D(0),
        )
        nav = cash + unsettled + receivable + marked
        peak = max(peak, nav)
        dd = 1 - nav / peak
        maxdd = max(maxdd, dd)
        row = book["daily"][len(daily)]
        assert str(day) == row["date"]
        assert (nav, cash, unsettled, receivable, marked) == tuple(
            D(row[k]) for k in ("nav_usd", *FIELDS)
        )
        assert (len(positions), len(claims)) == (
            row["position_count"],
            row["receivable_count"],
        ) and abs(dd - D(row["drawdown"])) < D("1e-38")
        if str(day) in book["checkpoints"]:
            assert positions == {
                k: D(v) for (k, v) in book["checkpoints"][str(day)]["positions"].items()
            }
        if str(day) in book["decisions"]:
            audit = book["decisions"][str(day)]
            assert (
                positions == {k: D(v) for (k, v) in audit["signal_positions"].items()}
                and cash == D(audit["settled_cash_on_signal_usd"])
                and (nav == D(audit["signal_nav_usd"]))
            )
            states[str(day)] = (dict(positions), cash, dict(pending), dict(claims), nav)
        daily.append((str(day), nav, cash, unsettled, receivable, marked))
    assert len(daily) <= len(book["daily"])
    if stop is None:
        assert len(daily) == len(book["daily"])
    assert fills == [
        (d, k, D(q), D(p), D(f))
        for (d, k, q, p, f) in book["fills"]
        if stop is None or d < stop["day"]
    ]
    assert issued == [
        (
            r["date"],
            r["security_id"],
            D(r["opening_lots"]),
            D(r["cash_per_share_usd"]),
            r["payable_on"],
            r["status"],
        )
        for r in book["dated_rights"]
        if stop is None or r["date"] < stop["day"]
    ]
    if stop is None:
        assert sales == {
            d: [
                (r["execution_day"], r["security_id"], D(r["net_sale_receivable_usd"]))
                for r in rows
            ]
            for (d, rows) in book["sale_proceeds_by_release"].items()
        }
        account = book["accounting"]
        assert (notional, fees, nav, receivable, unsettled, paid) == tuple(
            D(account[k])
            for k in (
                "traded_notional_usd",
                "fees_usd",
                "terminal_nav_usd",
                "ending_receivables_usd",
                "ending_unsettled_sales_usd",
                "gross_distributions_usd",
            )
        )
        assert paid_count == account["released_dividend_claims"] and abs(
            maxdd - D(account["maximum_drawdown"])
        ) < D("1e-38")
    return {
        "positions": positions,
        "cash": cash,
        "pending": pending,
        "claims": claims,
        "daily": daily,
        "states": states,
        "fills": fills,
        "fees": fees,
        "notional": notional,
        "paid": paid,
        "payment": payment,
        "stop": stop,
        "refusals": dict(refusals),
        "sales": sales,
        "max_drawdown": maxdd,
    }


def archive_check(args):
    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "f90e0d7186aeb4a9f569fe9a887d9d51ec94c9014fd5aa42b3a4361a4b1b44e3"
    )
    proto_raw = (HERE / "protocol.json").read_bytes()
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"] == PROTOCOL
    protocol = json.loads(proto_raw)
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    parent, accepted, old_pairs = p19.load_protocol()
    transferred = deepcopy(parent)
    transferred["market"].update(protocol["market"])
    transferred["seeds"] = deepcopy(protocol["seeds"])
    pairs = {
        date.fromisoformat(protocol["market"][f"{tag}_signal"]): date.fromisoformat(
            protocol["market"][f"{tag}_execution"]
        )
        for tag in ("first", "second")
    }
    calendar_path = p19.ROOT / "research/stages/s04/next/month_end_application.csv"
    assert sha256(calendar_path.read_bytes()).hexdigest() == protocol["calendar_sha256"]
    with calendar_path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    expected = [
        r for r in rows if date.fromisoformat(r["signal_date"]) > max(old_pairs)
    ][:2]
    assert pairs == {
        date.fromisoformat(r["signal_date"]): date.fromisoformat(r["trade_date"])
        for r in expected
    }
    assert result["signal_pairs"] == {str(k): str(v) for k, v in pairs.items()}
    tape, *_ = p19.inputs(transferred, accepted, pairs)
    sessions = pd.read_csv(Path.cwd() / "data/release_v1/market_inputs/sessions.csv")[
        "session_date"
    ].tolist()
    index = sessions.index("2021-06-01")
    assert sessions[index : index + 4] == [
        "2021-06-01",
        "2021-06-02",
        "2021-06-03",
        "2021-06-04",
    ]
    assert tape[4][date(2021, 6, 1)] == date(2021, 6, 4)
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": PROTOCOL,
        "status": result["status"],
        "branches": {},
        "sale_settlement": "2021-06-03 T+2; proceeds available 2021-06-04 open",
        "scope": "original conditional tape and saved orders; not an independent policy or risk check",
    }
    books = {}
    for name, book in result["books"].items():
        for signal, audit in book["decisions"].items():
            orders = book["execution"][signal]["orders"]
            reserve = sum(
                (
                    D(r["lots"]) * D(r["limit_usd"]) * D("1.0003")
                    for r in orders
                    if D(r["lots"]) > 0
                ),
                D(0),
            )
            if "policy_limit_reserve_usd" in audit:
                assert (
                    reserve
                    == D(audit["policy_limit_reserve_usd"])
                    <= D(audit["settled_cash_on_signal_usd"])
                )
            if "policy_marked_usd" in audit:
                marked = sum(
                    (
                        D(r["lots"]) * D(audit["signal_marks_usd"][r["security_id"]])
                        for r in orders
                        if D(r["lots"]) > 0
                    ),
                    D(0),
                )
                assert (
                    marked
                    == D(audit["policy_marked_usd"])
                    <= D(audit["policy_budget_usd"])
                )
        book_replay = replay(book, tape, False)
        books[name] = book_replay
        stop = book_replay["stop"]
        expected_stop = result.get("stops", {}).get(name)
        if stop:
            assert expected_stop is not None and all(
                stop[k] == str(expected_stop[k])
                for k in ("day", "key", "reason", "held_units")
            )
            state = expected_stop["state_at_stop"]
            assert book_replay["positions"] == {
                k: D(v) for k, v in state["positions"].items()
            }
            assert book_replay["cash"] + sum(
                book_replay["pending"].values(), D(0)
            ) == D(state["cash_including_unsettled_usd"])
            assert {str(k): v for k, v in book_replay["pending"].items()} == {
                str(k): D(v) for k, v in state["unsettled_sales_usd"].items()
            }
            assert {k: v[1] for k, v in book_replay["claims"].items()} == {
                k: D(v) for k, v in state["other_known_claims_usd"].items()
            }
            assert state["nav"] is None
        else:
            assert expected_stop is None
        last = book_replay["daily"][-1]
        out["branches"][name] = {
            "last_date": last[0],
            "nav_usd": str(last[1]),
            "cash_usd": str(last[2]),
            "pending_sales_usd": str(last[3]),
            "dividend_receivables_usd": str(last[4]),
            "marked_positions_usd": str(last[5]),
            "fees_usd": str(book_replay["fees"]),
            "fills": len(book_replay["fills"]),
            "refusals": book_replay["refusals"],
            "sale_release_dates": sorted(book_replay["sales"]),
            "stop": stop,
            "completed_days": len(book_replay["daily"]),
        }
    a, b = books["group_repeat"], books["group_first"]
    assert a["states"] == b["states"]
    cutoff = protocol["market"]["second_execution"]
    assert [r for r in a["daily"] if r[0] < cutoff] == [
        r for r in b["daily"] if r[0] < cutoff
    ]
    assert [r for r in a["fills"] if r[0] < cutoff] == [
        r for r in b["fills"] if r[0] < cutoff
    ]
    if result["status"] == "complete":
        out["contrasts"] = {}
        for name, (left, right) in {
            "repeat_minus_first_only": ("group_repeat", "group_first"),
            "first_only_minus_reference": ("group_first", "reference"),
            "repeat_minus_reference": ("group_repeat", "reference"),
        }.items():
            aa, bb = books[left], books[right]
            av, bv = aa["daily"][-1], bb["daily"][-1]
            recorded = result["comparisons"][name]
            delta = av[1] - bv[1]
            components = [av[i] - bv[i] for i in (2, 3, 4, 5)]
            loggap = (av[1].ln() - bv[1].ln()) * D(10000)
            assert sum(components, D(0)) == delta == D(recorded["nav_delta_usd"])
            assert dict(zip(FIELDS, components, strict=True)) == {
                k: D(v) for k, v in recorded["nav_components_delta_usd"].items()
            }
            assert abs(loggap - D(recorded["net_log_delta_bps"])) < D("1e-30")
            assert (aa["positions"] == bb["positions"]) == recorded[
                "terminal_positions_equal"
            ]
            out["contrasts"][name] = {
                "nav_delta_usd": str(delta),
                "net_log_delta_bps": str(loggap),
                "components_usd": {
                    k: str(v) for k, v in zip(FIELDS, components, strict=True)
                },
            }
    else:
        assert result["status"] == "blocked_ledger" and any(
            x["stop"] for x in books.values()
        )
        out["contrasts"] = "terminal contrast unavailable after ledger stop"
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P23 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    day = date(2021, 4, 30)
    row = {
        "date": str(day),
        "nav_usd": "100000",
        "settled_cash_usd": "100000",
        "unsettled_sales_usd": "0",
        "dividend_receivables_usd": "0",
        "marked_positions_usd": "0",
        "position_count": 0,
        "receivable_count": 0,
        "drawdown": "0",
    }
    accounting = {
        "traded_notional_usd": "0",
        "fees_usd": "0",
        "terminal_nav_usd": "100000",
        "ending_receivables_usd": "0",
        "ending_unsettled_sales_usd": "0",
        "gross_distributions_usd": "0",
        "released_dividend_claims": 0,
        "maximum_drawdown": "0",
    }
    book = {
        "daily": [row],
        "execution": {},
        "checkpoints": {},
        "decisions": {},
        "fills": [],
        "dated_rights": [],
        "sale_proceeds_by_release": {},
        "accounting": accounting,
    }
    assert replay(book, (None, {}, None, {day: None}, {}, None, set(), set()), False)[
        "cash"
    ] == D(100000)
    print("synthetic book passed")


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
