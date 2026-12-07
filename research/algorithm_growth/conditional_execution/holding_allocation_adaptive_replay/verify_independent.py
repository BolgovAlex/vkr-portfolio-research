"""Independent Decimal replay of P19 saved orders through the first unknown right."""

import argparse
import json
from collections import Counter
from decimal import Decimal as D
from decimal import getcontext
from hashlib import sha256
from pathlib import Path

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run,
)

getcontext().prec = 50
HERE = Path(__file__).resolve().parent
EXPECTED = "3eb7c99d514a0bfe4661f7ca61a802454bb4447a440751b0e3f8b3aafc45f821"


def execute():
    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == EXPECTED
    result = json.loads(raw)
    protocol, accepted, pairs = run.load_protocol()
    tape, _, _, rights, *_ = run.inputs(protocol, accepted, pairs)
    marks, events, _, clocks, _, _, halts, traded, *_ = tape
    fee = D(protocol["market"]["fee_bps"]) / D(10000)
    assert result["status"] == "blocked_ledger"
    output = {
        "result_sha256": EXPECTED,
        "status": "blocked_ledger",
        "branches": {},
        "scope": "conditional tape and saved orders; no second decision or terminal contrast",
        "tax_scope": "gross dividend rights; no separate tax accounting checked",
    }
    completed = {}
    for name, book in result["books"].items():
        positions, cash, claims, fills = (
            {},
            D(protocol["market"]["starting_settled_cash_usd"]),
            {},
            [],
        )
        right_rows, daily, fees, notional, peak, max_dd = [], [], D(0), D(0), cash, D(0)
        batch = book["execution"]["2021-02-26"]
        assert batch["scheduled_close"] == "2021-03-01"
        orders = batch["orders"]
        assert len({r["security_id"] for r in orders}) == len(orders)
        statuses = Counter()
        for day in sorted(clocks):
            for key, event in sorted(events.get(day, {}).items()):
                if key not in positions:
                    continue
                if event.cash_failure or event.basis_failure:
                    stop = result["stops"][name]
                    assert (
                        str(day) == stop["day"]
                        and key == stop["key"]
                        and event.event_status
                        == stop["reason"]
                        == "unresolved_cash_amount_or_payment"
                    )
                    assert (
                        positions[key] == D(stop["held_units"])
                        and stop["state_at_stop"]["nav"] is None
                    )
                    state = stop["state_at_stop"]
                    assert {
                        k: D(v) for k, v in state["positions"].items()
                    } == positions and D(state["cash_including_unsettled_usd"]) == cash
                    assert not state["unsettled_sales_usd"]
                    assert {
                        k: D(v) for k, v in state["other_known_claims_usd"].items()
                    } == {k: v[1] for k, v in claims.items()}
                    break
                assert (
                    D(str(event.split_ratio)) == 1
                    and event.event_type == "dividends"
                    and event.event_status == "cash_amount_and_payable_supported"
                )
                amount = positions[key] * D(str(event.cash_usd))
                due = event.payable_on.date()
                claims[f"{key}:{day}"] = (due, amount)
                right_rows.append(
                    (str(day), key, positions[key], D(str(event.cash_usd)), str(due))
                )
            else:
                for key, (due, value) in list(claims.items()):
                    if due <= day:
                        cash += value
                        del claims[key]
                if str(day) == batch["scheduled_close"]:
                    for row in orders:
                        key = row["security_id"]
                        qty = D(row["lots"])
                        limit = D(row["limit_usd"])
                        assert qty > 0 and qty == qty.to_integral_value()
                        px = D(
                            str(
                                marks.at[(str(day), key), "nominal_close_candidate_usd"]
                            )
                        )
                        assert (
                            px == D(row["modeled_close_usd"])
                            and (day, key) in traded
                            and (day, key) not in halts
                        )
                        assert row["native_trade_access"] and not row["source_halt"]
                        status = (
                            "outside_presubmitted_limit" if px > limit else "filled"
                        )
                        assert row["status"] == status
                        statuses[status] += 1
                        if status == "filled":
                            cost = qty * px
                            commission = cost * fee
                            assert (
                                commission == D(row["fee_usd"])
                                and cash >= cost + commission
                            )
                            cash -= cost + commission
                            fees += commission
                            notional += cost
                            positions[key] = positions.get(key, D(0)) + qty
                            fills.append((str(day), key, qty, px, commission))
                        else:
                            assert row["fee_usd"] is None
                    assert dict(statuses) == batch["status_counts"]
                receivable = sum((v for _, v in claims.values()), D(0))
                marked = sum(
                    (
                        qty
                        * D(
                            str(
                                marks.at[(str(day), key), "nominal_close_candidate_usd"]
                            )
                        )
                        for key, qty in positions.items()
                    ),
                    D(0),
                )
                nav = cash + receivable + marked
                peak = max(peak, nav)
                dd = 1 - nav / peak
                max_dd = max(max_dd, dd)
                row = book["daily"][len(daily)]
                assert str(day) == row["date"]
                assert (nav, cash, D(0), receivable, marked) == tuple(
                    D(row[k])
                    for k in (
                        "nav_usd",
                        "settled_cash_usd",
                        "unsettled_sales_usd",
                        "dividend_receivables_usd",
                        "marked_positions_usd",
                    )
                )
                assert (len(positions), len(claims)) == (
                    row["position_count"],
                    row["receivable_count"],
                ) and abs(dd - D(row["drawdown"])) < D("1e-38")
                if str(day) in book["checkpoints"]:
                    assert positions == {
                        k: D(v)
                        for k, v in book["checkpoints"][str(day)]["positions"].items()
                    }
                daily.append(
                    (str(day), str(nav), str(cash), str(receivable), str(marked))
                )
                continue
            break
        else:
            raise AssertionError("expected unresolved corporate action missing")
        assert len(daily) == len(book["daily"]) == 10
        assert fills == [(d, k, D(q), D(p), D(f)) for d, k, q, p, f in book["fills"]]
        assert right_rows == [
            (
                r["date"],
                r["security_id"],
                D(r["opening_lots"]),
                D(r["cash_per_share_usd"]),
                r["payable_on"],
            )
            for r in book["dated_rights"]
        ]
        assert (
            not book["sale_proceeds_by_release"]
            and not rights.spin_offs
            and not rights.split_fractions
        )
        account = book["accounting"]
        assert (notional, fees, nav, receivable) == tuple(
            D(account[k])
            for k in (
                "traded_notional_usd",
                "fees_usd",
                "terminal_nav_usd",
                "ending_receivables_usd",
            )
        )
        assert abs(max_dd - D(account["maximum_drawdown"])) < D("1e-38")
        assert (
            account["released_dividend_claims"] == 0
            and D(account["gross_distributions_usd"]) == 0
        )
        completed[name] = (positions, cash, claims, daily, orders, fills)
        output["branches"][name] = {
            "completed_sessions": len(daily),
            "last_complete": daily[-1][0],
            "last_nav_usd": str(nav),
            "cash_usd": str(cash),
            "receivables_usd": str(receivable),
            "marked_positions_usd": str(marked),
            "positions": len(positions),
            "fills": len(fills),
            "refusals": dict(statuses),
            "fees_usd": str(fees),
            "pending_sales_usd": "0",
            "known_rights": len(claims),
            "blocked_day": str(day),
            "blocked_key": key,
            "blocked_reason": event.event_status,
            "event_cash_failure": bool(event.cash_failure),
            "event_cash_usd_raw": str(event.cash_usd),
            "event_payable_raw": str(event.payable_on),
        }
    assert completed["group_repeat"] == completed["group_first"]
    assert (
        result["books"]["group_repeat"]["decisions"]["2021-02-26"]
        == result["books"]["group_first"]["decisions"]["2021-02-26"]
    )
    assert (
        set(result["books"]["group_repeat"]["decisions"])
        == set(result["books"]["group_first"]["decisions"])
        == {"2021-02-26"}
    )
    output["group_repeat_vs_group_first"] = (
        "identical observed prefix through 2021-03-11; second decision not reached"
    )
    output["contrasts"] = (
        "terminal contrasts unavailable; no conclusion about repeated application"
    )
    return output


from datetime import date

import pandas as pd


def execute_dvn():
    amendment_raw = (HERE / "dvn_cash.json").read_bytes()
    assert (
        sha256(amendment_raw).hexdigest()
        == "b2d2019aaff4f20ce564f525202af8cbc4816a0fec959ec94c89097ea6b2bbe4"
    )
    amendment = json.loads(amendment_raw)
    amend = amendment["event"]
    raw = (HERE / "result_dvn.json").read_bytes()
    assert (
        sha256(raw).hexdigest()
        == "7215c5bf55fd9e192bd09ce4f7ebc645d7b4dbf9c7e0fd31f3c5bd991709ad65"
    )
    result = json.loads(raw)
    previous = json.loads((HERE / "result.json").read_bytes())
    assert (
        result["status"] == "complete"
        and result["cash_amendment_sha256"] == sha256(amendment_raw).hexdigest()
    )
    protocol, accepted, pairs = run.load_protocol()
    tape, *_ = run.inputs(protocol, accepted, pairs)
    marks, events, _, clocks, release, _, halts, traded, *_ = tape
    ex = date.fromisoformat(amend["ex_date"])
    due = date.fromisoformat(amend["payable_on"])
    key = amend["security_id"]
    original = events[ex][key]
    assert (original.source_symbol, original.v1_security_id) == (
        amend["ticker"],
        amend["issuer_id"],
    )
    assert (
        original.cash_failure
        and not original.basis_failure
        and original.event_status == "unresolved_cash_amount_or_payment"
    )
    assert (
        pd.isna(original.payable_on)
        and D(str(original.cash_usd)) == 0
        and original.split_ratio == 1
    )
    rows = pd.read_parquet(
        Path.cwd() / "research/data_foundation/s04/development_path_events.parquet",
        columns=["security_id", "date"],
        filters=[("security_id", "=", key)],
    )
    assert rows.date.eq(pd.Timestamp(ex)).sum() == 1
    fixed = D("0.11")
    variable = D("0.19")
    amount = fixed + variable
    assert (
        amount == D(amend["cash_per_share_usd"]) == D("0.30")
        and due == date(2021, 3, 31)
        and ex == date(2021, 3, 12)
    )
    fee = D(protocol["market"]["fee_bps"]) / 10000
    output = {
        "result_sha256": sha256(raw).hexdigest(),
        "amendment_sha256": sha256(amendment_raw).hexdigest(),
        "status": "complete",
        "sources": [
            "https://investors.devonenergy.com/investors/press-releases/press-release-details/2020/Devon-Energy-Announces-First-Quarter-2021-Cash-Dividend-for-Common-Stockholders/default.aspx",
            "https://www.devonenergy.com/news/2021/Devon-Energy-Announces-Industry-First-Variable-Cash-Dividend-for-Common-Stockholders",
            "https://www.sec.gov/Archives/edgar/data/1090012/000156459021023786/dvn-10q_20210331.htm",
        ],
        "branches": {},
        "scope": "conditional tape and saved orders, not independent policy generation or risk admission",
    }
    reconstructed = {}
    for name, book in result["books"].items():
        positions = {}
        cash = D(100000)
        pending = {}
        claims = {}
        fills = []
        issued = []
        daily = []
        fees = notional = paid = D(0)
        paid_count = 0
        peak = cash
        maxdd = D(0)
        sale_rows = {}
        dvn_payments = []
        batches = {
            date.fromisoformat(b["scheduled_close"]): b
            for b in book["execution"].values()
        }
        assert len(batches) == 2
        for day in sorted(clocks):
            cash += pending.pop(day, D(0))
            for symbol, event in sorted(events.get(day, {}).items()):
                if symbol not in positions:
                    continue
                if day == ex and symbol == key:
                    assert event.cash_failure
                    value = amount
                    pay = due
                else:
                    assert (
                        not event.cash_failure
                        and not event.basis_failure
                        and event.split_ratio == 1
                    )
                    assert (
                        event.event_type == "dividends"
                        and event.event_status == "cash_amount_and_payable_supported"
                    )
                    value = D(str(event.cash_usd))
                    pay = event.payable_on.date()
                claims[f"{symbol}:{day}"] = (pay, positions[symbol] * value)
                issued.append((str(day), symbol, positions[symbol], value, str(pay)))
            for claim, (pay, value) in list(claims.items()):
                if pay <= day:
                    cash += value
                    paid += value
                    paid_count += 1
                    if claim == f"{key}:{ex}":
                        dvn_payments.append((str(day), str(value)))
                    del claims[claim]
            if day in batches:
                batch = batches[day]
                counts = Counter()
                orders = batch["orders"]
                assert len({r["security_id"] for r in orders}) == len(orders)
                for row in orders:
                    symbol = row["security_id"]
                    q = D(row["lots"])
                    limit = D(row["limit_usd"])
                    px = D(
                        str(marks.at[(str(day), symbol), "nominal_close_candidate_usd"])
                    )
                    assert (
                        q
                        and q == q.to_integral_value()
                        and px == D(row["modeled_close_usd"])
                    )
                    assert (
                        (day, symbol) in traded
                        and (day, symbol) not in halts
                        and row["native_trade_access"]
                        and not row["source_halt"]
                    )
                    works = px <= limit if q > 0 else px >= limit
                    status = "filled" if works else "outside_presubmitted_limit"
                    assert status == row["status"]
                    counts[status] += 1
                    if works:
                        cost = abs(q) * px
                        commission = cost * fee
                        fees += commission
                        notional += cost
                        assert commission == D(row["fee_usd"])
                        if q > 0:
                            assert cash >= cost + commission
                            cash -= cost + commission
                        else:
                            assert positions.get(symbol, D(0)) >= -q
                            settle = release[day]
                            net = cost - commission
                            pending[settle] = pending.get(settle, D(0)) + net
                            sale_rows.setdefault(str(settle), []).append(
                                (str(day), symbol, net)
                            )
                        positions[symbol] = positions.get(symbol, D(0)) + q
                        if positions[symbol] == 0:
                            del positions[symbol]
                        fills.append((str(day), symbol, q, px, commission))
                    else:
                        assert row["fee_usd"] is None
                assert dict(counts) == batch["status_counts"]
            receivable = sum((v for _, v in claims.values()), D(0))
            unsettled = sum(pending.values(), D(0))
            marked = sum(
                (
                    q
                    * D(
                        str(marks.at[(str(day), symbol), "nominal_close_candidate_usd"])
                    )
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
                D(row[k])
                for k in (
                    "nav_usd",
                    "settled_cash_usd",
                    "unsettled_sales_usd",
                    "dividend_receivables_usd",
                    "marked_positions_usd",
                )
            )
            assert (
                len(positions) == row["position_count"]
                and len(claims) == row["receivable_count"]
                and abs(dd - D(row["drawdown"])) < D("1e-38")
            )
            if str(day) in book["checkpoints"]:
                assert positions == {
                    k: D(v)
                    for k, v in book["checkpoints"][str(day)]["positions"].items()
                }
            if str(day) in book["decisions"]:
                audit = book["decisions"][str(day)]
                assert positions == {
                    k: D(v) for k, v in audit["signal_positions"].items()
                }
                assert cash == D(audit["settled_cash_on_signal_usd"]) and nav == D(
                    audit["signal_nav_usd"]
                )
            if day < ex:
                assert row == previous["books"][name]["daily"][len(daily)]
            daily.append((str(day), nav, cash, unsettled, receivable, marked))
        assert len(daily) == 25 and fills == [
            (d, k, D(q), D(p), D(f)) for d, k, q, p, f in book["fills"]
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
        ]
        assert sale_rows == {
            d: [
                (r["execution_day"], r["security_id"], D(r["net_sale_receivable_usd"]))
                for r in rows
            ]
            for d, rows in book["sale_proceeds_by_release"].items()
        }
        assert dvn_payments == [("2021-03-31", "0.30")]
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
        reconstructed[name] = (
            positions,
            cash,
            pending,
            claims,
            daily,
            book["execution"],
            fills,
        )
        output["branches"][name] = {
            "daily": len(daily),
            "terminal_nav_usd": str(nav),
            "cash_usd": str(cash),
            "pending_sales_usd": str(unsettled),
            "receivables_usd": str(receivable),
            "marked_positions_usd": str(marked),
            "fees_usd": str(fees),
            "fills": len(fills),
            "dvn_payment": [list(item) for item in dvn_payments],
            "sale_release_dates": sorted(sale_rows),
        }
    assert (
        reconstructed["group_repeat"]
        == reconstructed["group_first"]
        == reconstructed["reference"]
    )
    for comparison in result["comparisons"].values():
        assert (
            D(comparison["nav_delta_usd"]) == 0
            and D(comparison["net_log_delta_bps"]) == 0
        )
        assert (
            all(D(x) == 0 for x in comparison["nav_components_delta_usd"].values())
            and comparison["terminal_positions_equal"]
        )
    assert (
        not result["repeat_submitted_distinct"]
        and result["second_fills_equal_for_fixed_first_package"]
        and not result["positive_repeat_effect_this_prefix"]
    )
    output["comparison"] = (
        "all saved orders, fills and reconstructed books equal; terminal NAV deltas zero"
    )
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--dvn", action="store_true")
    args = parser.parse_args()
    output = execute_dvn() if args.dvn else execute()
    path = HERE / (
        "independent_result_dvn.json" if args.dvn else "independent_result.json"
    )
    if args.check:
        assert json.loads(path.read_text()) == output
        print("independent_result.json matches independent replay")
    else:
        path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
