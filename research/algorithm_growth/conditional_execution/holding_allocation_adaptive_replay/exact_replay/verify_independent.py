"""Independent Decimal replay of P22 saved orders on raw and amended tapes."""

import argparse
import json
from collections import Counter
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
    marks, events, _, clocks, release, _, halts, traded, *_ = tape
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
                    and event.event_status == "cash_amount_and_payable_supported"
                )
                value = D(str(event.cash_usd))
                due = event.payable_on.date()
            claims[f"{symbol}:{day}"] = (due, positions[symbol] * value)
            issued.append((str(day), symbol, positions[symbol], value, str(due)))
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
                elif (qty > 0 and px > limit) or (qty < 0 and px < limit):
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
        receivable = sum((v for _, v in claims.values()), D(0))
        unsettled = sum(pending.values(), D(0))
        marked = sum(
            (
                q * D(str(marks.at[(str(day), symbol), "nominal_close_candidate_usd"]))
                for symbol, q in positions.items()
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
                k: D(v) for k, v in book["checkpoints"][str(day)]["positions"].items()
            }
        if str(day) in book["decisions"]:
            audit = book["decisions"][str(day)]
            assert (
                positions == {k: D(v) for k, v in audit["signal_positions"].items()}
                and cash == D(audit["settled_cash_on_signal_usd"])
                and nav == D(audit["signal_nav_usd"])
            )
            states[str(day)] = (dict(positions), cash, dict(pending), dict(claims), nav)
        daily.append((str(day), nav, cash, unsettled, receivable, marked))
    assert len(daily) <= len(book["daily"])
    if stop is None:
        assert len(daily) == len(book["daily"])
    assert fills == [
        (d, k, D(q), D(p), D(f))
        for d, k, q, p, f in book["fills"]
        if stop is None or d < stop["day"]
    ]
    assert issued == [
        (
            r["date"],
            r["security_id"],
            D(r["opening_lots"]),
            D(r["cash_per_share_usd"]),
            r["payable_on"],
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
            for d, rows in book["sale_proceeds_by_release"].items()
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


def self_test():
    assert AMOUNT == D(".30")
    day = date(2021, 2, 26)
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
    tape = (None, {}, None, {day: None}, {}, None, set(), set())
    for amended in (False, True):
        result = replay(book, tape, amended)
        assert result["cash"] == D(100000) and result["stop"] is None
    print("synthetic book and Decimal arithmetic passed")


def archive_check(args):
    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "0cda369a935b7075f591eefc7ec9ee19eabdc2461688aa6adfcee9f0d7ffa307"
    )
    protocol_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(protocol_raw)
    assert sha256(protocol_raw).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    amendment = json.loads((HERE.parent / "dvn_cash.json").read_bytes())
    assert D(amendment["event"]["cash_per_share_usd"]) == AMOUNT
    market, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(market, accepted, pairs)
    sessions = pd.read_csv(Path.cwd() / "data/release_v1/market_inputs/sessions.csv")[
        "session_date"
    ].tolist()
    i = sessions.index("2021-04-01")
    assert sessions[i : i + 4] == [
        "2021-04-01",
        "2021-04-05",
        "2021-04-06",
        "2021-04-07",
    ]
    assert tape[4][date(2021, 4, 1)] == date(2021, 4, 7)
    event = tape[1][DVN][KEY]
    assert (
        event.cash_failure
        and not event.basis_failure
        and pd.isna(event.payable_on)
        and D(str(event.cash_usd)) == 0
    )
    assert (event.source_symbol, event.v1_security_id) == (
        "DVN",
        "US.CIK0001090012.COMMON",
    )
    assert (
        result["unchanged_reference_book"]
        and result["books"]["reference"]
        == json.loads((HERE.parent / "result_dvn.json").read_bytes())["books"][
            "reference"
        ]
    )
    chosen = json.loads((HERE.parent / "exact_search/result.json").read_bytes())[
        "result_orders"
    ]
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": result["protocol_sha256"],
        "branches": {},
        "contrasts": {},
        "sale_settlement": "2021-04-06 T+2; proceeds available 2021-04-07 open",
        "scope": "conditional tape and saved orders; not an independent policy or risk check",
    }
    books = {}
    uncorrected = {}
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
            marked = sum(
                (
                    D(r["lots"]) * D(audit["signal_marks_usd"][r["security_id"]])
                    for r in orders
                    if D(r["lots"]) > 0
                ),
                D(0),
            )
            assert (
                reserve
                == D(audit["policy_limit_reserve_usd"])
                <= D(audit["settled_cash_on_signal_usd"])
            )
            assert (
                marked == D(audit["policy_marked_usd"]) == D(audit["policy_budget_usd"])
            )
        rebuilt = replay(book, tape, True)
        books[name] = rebuilt
        uncorrected[name] = replay(book, tape, False)
        stop = uncorrected[name]["stop"]
        expected_stop = result["uncorrected_stops"].get(name)
        if stop:
            assert expected_stop is not None and all(
                stop[k] == str(expected_stop[k])
                for k in ("day", "key", "reason", "held_units")
            )
        else:
            assert expected_stop is None
        assert (
            rebuilt["daily"][: len(uncorrected[name]["daily"])]
            == uncorrected[name]["daily"]
        )
        assert (
            rebuilt["fills"][: len(uncorrected[name]["fills"])]
            == uncorrected[name]["fills"]
        )
        if name in ("group_repeat", "group_first"):
            actual = [
                [r["security_id"], r["lots"], r["limit_usd"]]
                for r in book["execution"]["2021-02-26"]["orders"]
            ]
            assert actual == chosen
        last = rebuilt["daily"][-1]
        out["branches"][name] = {
            "last_date": last[0],
            "nav_usd": str(last[1]),
            "cash_usd": str(last[2]),
            "pending_sales_usd": str(last[3]),
            "dividend_receivables_usd": str(last[4]),
            "marked_positions_usd": str(last[5]),
            "fees_usd": str(rebuilt["fees"]),
            "fills": len(rebuilt["fills"]),
            "refusals": rebuilt["refusals"],
            "sales_release_dates": sorted(rebuilt["sales"]),
            "dvn_payments": [list(x) for x in rebuilt["payment"]],
            "raw_stop": stop,
            "max_drawdown": str(rebuilt["max_drawdown"]),
        }
    a, b = books["group_repeat"], books["group_first"]
    assert a["states"] == b["states"]
    assert [x for x in a["daily"] if x[0] <= "2021-03-31"] == [
        x for x in b["daily"] if x[0] <= "2021-03-31"
    ]
    assert [x for x in a["fills"] if x[0] < "2021-04-01"] == [
        x for x in b["fills"] if x[0] < "2021-04-01"
    ]
    comparison_names = {
        "repeat_minus_first_only": ("group_repeat", "group_first"),
        "first_only_minus_reference": ("group_first", "reference"),
        "repeat_minus_reference": ("group_repeat", "reference"),
    }
    for name, (left, right) in comparison_names.items():
        aa, bb = books[left], books[right]
        av, bv = aa["daily"][-1], bb["daily"][-1]
        recorded = result["comparisons"][name]
        delta = av[1] - bv[1]
        components = [av[i] - bv[i] for i in (2, 3, 4, 5)]
        assert sum(components, D(0)) == delta == D(recorded["nav_delta_usd"])
        assert dict(zip(FIELDS, components, strict=True)) == {
            k: D(v) for k, v in recorded["nav_components_delta_usd"].items()
        }
        loggap = (av[1].ln() - bv[1].ln()) * D(10000)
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
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P22 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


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
