"""Удержание трех замороженных книг после сделок P29 до следующего сигнала."""

import json
from argparse import ArgumentParser
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from decimal import InvalidOperation, localcontext
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
from threadpoolctl import threadpool_limits

from .. import run as p19

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "809fe9c60187e4811ef42d0ef773fec54533c2b0b81feb8504b25dc550ea2437"
FIELDS = p19.CASH_FIELDS
BRANCHES = ("candidate", "matched_control", "original_second")


def checked_inputs(require_implementation):
    path = HERE / "implementation.json"
    lock = path.read_bytes() if path.exists() else None
    if lock is None:
        assert not require_implementation
    else:
        files = json.loads(lock)
        assert set(files) == {"protocol.json", "run.py"}
        for name, digest in files.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    inputs = {
        name: p19.second.checked_json(HERE.parent / name, digest)
        for name, digest in protocol["inputs_sha256"].items()
        if name.endswith("result.json")
    }
    return protocol, inputs, None if lock is None else sha256(lock).hexdigest()


def initial_books(protocol, inputs):
    state = protocol["state"]
    start = state["initial_close"]
    assert tuple(state["branches"]) == BRANCHES
    p29 = inputs["matched_budget_replay/result.json"]
    p22 = inputs["exact_replay/result.json"]
    independent = inputs["matched_budget_replay/independent_result.json"]
    assert (
        independent["status"] == "complete"
        and independent["distinct_submitted"]
        and independent["distinct_filled"]
    )
    assert (
        independent["result_sha256"]
        == protocol["inputs_sha256"]["matched_budget_replay/result.json"]
    )
    assert p29["status"] == "complete" and p22["status"] == "complete"
    assert all(row["status"] == "group" for row in p29["gate_attempts"])
    assert p29["matched_comparison"] is not None
    mappings = {
        "candidate": (p29["replay"], "group_repeat"),
        "matched_control": (p29["replay"], "group_first"),
        "original_second": (p22, "group_first"),
    }
    result = {}
    for name, (source, arm) in mappings.items():
        book = source["books"][arm]
        point = book["checkpoints"][start]
        components = p29["book_end_components"][name]
        positions = {key: D(value) for key, value in point["positions"].items()}
        assert positions == {
            key: D(value) for key, value in components["positions"].items()
        }
        assert all(q > 0 for q in positions.values())
        assert all(D(point[k]) == D(components[k]) for k in ("nav_usd", *FIELDS))
        assert sum((D(point[k]) for k in FIELDS), D(0)) == D(point["nav_usd"])
        sales = {}
        for day, rows in book["sale_proceeds_by_release"].items():
            if day > start:
                sales[date.fromisoformat(day)] = [dict(row) for row in rows]
        assert sum(
            (
                D(row["net_sale_receivable_usd"])
                for rows in sales.values()
                for row in rows
            ),
            D(0),
        ) == D(point["unsettled_sales_usd"])
        claims = []
        for row in source["ending_dividend_claims"][arm]:
            item = dict(row)
            item["origin"] = "initial"
            item["receivable_usd"] = D(item["receivable_usd"])
            item["payable_on"] = date.fromisoformat(item["payable_on"])
            assert item["payable_on"] > date.fromisoformat(start)
            claims.append(item)
        assert sum((row["receivable_usd"] for row in claims), D(0)) == D(
            point["dividend_receivables_usd"]
        )
        verified = independent["branches"][name]
        assert verified["stop"] is None and verified["last_date"] == start
        for actual, independent_key in (
            ("nav_usd", "nav_usd"),
            ("settled_cash_usd", "cash_usd"),
            ("unsettled_sales_usd", "pending_sales_usd"),
            ("dividend_receivables_usd", "dividend_receivables_usd"),
            ("marked_positions_usd", "marked_positions_usd"),
        ):
            assert D(point[actual]) == D(verified[independent_key])
        result[name] = {
            "positions": positions,
            "cash": D(point["settled_cash_usd"]),
            "sales": sales,
            "claims": claims,
            "initial": {k: D(point[k]) for k in ("nav_usd", *FIELDS)},
        }
    for left, right in (
        ("candidate", "matched_control"),
        ("candidate", "original_second"),
        ("matched_control", "original_second"),
    ):
        pair = p29["matched_comparison"][left + "_minus_" + right]
        assert result[left]["initial"]["nav_usd"] - result[right]["initial"][
            "nav_usd"
        ] == D(pair["nav_delta_usd"])
        for field in FIELDS:
            assert result[left]["initial"][field] - result[right]["initial"][
                field
            ] == D(pair["nav_components_delta_usd"][field])
    return result


def input_tape(protocol):
    parent, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(parent, accepted, pairs)
    market = parent["market"]
    plan = p19.ANNUAL.paired.load_json(p19.ANNUAL.HERE / "protocol.json")
    dates = list(
        p19.ANNUAL.STRESS.annual.exchange_dates(
            date.fromisoformat(market["calibration_origin"]), plan["sessions"], 0
        )
    )
    start = date.fromisoformat(protocol["state"]["initial_close"])
    end = date.fromisoformat(protocol["state"]["terminal_signal"])
    span = [day for day in dates if start <= day <= end]
    assert span[0] == start and span[-1] == end
    assert len(span) - 1 == protocol["state"]["sessions_after_initial_close"]
    p23 = p19.second.checked_json(
        HERE.parent / "exact_transfer/protocol.json",
        protocol["inputs_sha256"]["exact_transfer/protocol.json"],
    )
    assert p23["market"]["first_signal"] == str(end)
    marks, events = tape[:2]
    assert (
        isinstance(marks, pd.DataFrame)
        and "nominal_close_candidate_usd" in marks.columns
    )
    assert marks.index.nlevels == 2
    return marks, events, span


def price(marks, day, key):
    try:
        value = D(str(marks.at[(str(day), key), "nominal_close_candidate_usd"]))
        return value if value.is_finite() and value > 0 else None
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None


def initial_check(books, marks, day):
    for name, book in books.items():
        marked = D(0)
        for key, qty in book["positions"].items():
            mark = price(marks, day, key)
            if mark is None:
                raise ValueError(f"initial_mark_missing: {name} {day} {key} {qty}")
            marked += qty * mark
        assert marked == book["initial"]["marked_positions_usd"]


def snapshot(day, book, marks):
    pending = sum(
        (
            D(row["net_sale_receivable_usd"])
            for rows in book["sales"].values()
            for row in rows
        ),
        D(0),
    )
    receivable = sum((row["receivable_usd"] for row in book["claims"]), D(0))
    marked = sum(
        (qty * price(marks, day, key) for key, qty in book["positions"].items()), D(0)
    )
    components = {
        "settled_cash_usd": book["cash"],
        "unsettled_sales_usd": pending,
        "dividend_receivables_usd": receivable,
        "marked_positions_usd": marked,
    }
    return {
        "date": day,
        "nav_usd": sum(components.values(), D(0)),
        **components,
        "positions": dict(book["positions"]),
        "open_claims": deepcopy(book["claims"]),
        "unsettled_sales": {
            str(day): deepcopy(rows) for day, rows in book["sales"].items()
        },
    }


def actions_for_day(day, book, marks, events):
    changes = []
    positions = dict(book["positions"])
    for key, action in sorted(events.get(day, {}).items()):
        if key not in positions:
            continue
        qty = positions[key]
        reason = None
        if action.cash_failure or action.basis_failure:
            reason = str(action.event_status)
        else:
            try:
                ratio = D(str(action.split_ratio))
                cash = D(str(action.cash_usd))
                if (
                    not ratio.is_finite()
                    or ratio <= 0
                    or not cash.is_finite()
                    or cash < 0
                ):
                    reason = "invalid_action_values"
                elif ratio != 1:
                    if action.event_type != "splits" or cash != 0:
                        reason = "unsupported_combined_action"
                    else:
                        positions[key] = qty * ratio
                        changes.append(
                            {
                                "type": "split",
                                "date": day,
                                "security_id": key,
                                "opening_lots": qty,
                                "ratio": ratio,
                                "new_lots": positions[key],
                            }
                        )
                elif action.event_type == "dividends":
                    if pd.isna(action.payable_on) or action.event_status not in (
                        "cash_amount_and_payable_supported",
                        "confirmed_nominal_cash_from_issuer",
                    ):
                        reason = "unsupported_dividend_or_missing_payable"
                    else:
                        due = pd.Timestamp(action.payable_on).date()
                        if due < day:
                            reason = "payable_before_ex_date"
                        else:
                            changes.append(
                                {
                                    "type": "dividend",
                                    "date": day,
                                    "security_id": key,
                                    "opening_lots": qty,
                                    "cash_per_share_usd": cash,
                                    "payable_on": due,
                                    "receivable_usd": qty * cash,
                                    "origin": "new",
                                    "status": action.event_status,
                                }
                            )
                else:
                    reason = "unsupported_action_type"
            except (TypeError, ValueError, InvalidOperation, AttributeError):
                reason = "invalid_action_values"
        if reason:
            return None, {
                "date": day,
                "security_id": key,
                "held_lots": qty,
                "reason": reason,
            }
    for key, qty in sorted(positions.items()):
        if price(marks, day, key) is None:
            return None, {
                "date": day,
                "security_id": key,
                "held_lots": qty,
                "reason": "missing_or_invalid_mark",
            }
    return (positions, changes), None


def hold(books, marks, events, dates):
    books = deepcopy(books)
    initial_check(books, marks, dates[0])
    histories = {
        name: [snapshot(dates[0], book, marks)] for name, book in books.items()
    }
    flows = {name: [] for name in books}
    peak = {name: histories[name][0]["nav_usd"] for name in books}
    drawdown = {name: D(0) for name in books}
    stops = {}
    for day in dates[1:]:
        decisions = {}
        for name, book in books.items():
            decision, stop = actions_for_day(day, book, marks, events)
            if stop:
                stops[name] = stop
            else:
                decisions[name] = decision
        if stops:
            break
        for name, book in books.items():
            positions, changes = decisions[name]
            released = [
                row
                for due in sorted(book["sales"])
                if due <= day
                for row in book["sales"].pop(due)
            ]
            if released:
                amount = sum(
                    (D(row["net_sale_receivable_usd"]) for row in released), D(0)
                )
                book["cash"] += amount
                flows[name].append(
                    {
                        "type": "sale_release",
                        "date": day,
                        "amount_usd": amount,
                        "items": released,
                    }
                )
            book["positions"] = positions
            for change in changes:
                flows[name].append(change)
                if change["type"] == "dividend":
                    book["claims"].append(
                        {
                            "security_id": change["security_id"],
                            "ex_date": day,
                            "payable_on": change["payable_on"],
                            "receivable_usd": change["receivable_usd"],
                            "origin": "new",
                        }
                    )
            paid = [row for row in book["claims"] if row["payable_on"] <= day]
            book["claims"] = [row for row in book["claims"] if row["payable_on"] > day]
            if paid:
                amount = sum((row["receivable_usd"] for row in paid), D(0))
                book["cash"] += amount
                flows[name].append(
                    {
                        "type": "dividend_payment",
                        "date": day,
                        "amount_usd": amount,
                        "items": paid,
                    }
                )
            row = snapshot(day, book, marks)
            histories[name].append(row)
            peak[name] = max(peak[name], row["nav_usd"])
            drawdown[name] = max(drawdown[name], 1 - row["nav_usd"] / peak[name])
    return histories, flows, drawdown, stops


def contrasts(histories):
    out = {}
    for left, right in (
        ("candidate", "matched_control"),
        ("candidate", "original_second"),
        ("matched_control", "original_second"),
    ):
        a0, a1 = histories[left][0], histories[left][-1]
        b0, b1 = histories[right][0], histories[right][-1]
        assert a1["date"] == b1["date"]
        initial = a0["nav_usd"] - b0["nav_usd"]
        final = a1["nav_usd"] - b1["nav_usd"]
        components = {key: a1[key] - b1[key] for key in FIELDS}
        changes = {key: components[key] - (a0[key] - b0[key]) for key in FIELDS}
        assert sum(components.values(), D(0)) == final
        assert sum(changes.values(), D(0)) == final - initial
        out[left + "_minus_" + right] = {
            "initial_nav_delta_usd": initial,
            "last_common_nav_delta_usd": final,
            "delta_change_after_initial_usd": final - initial,
            "component_deltas_usd": components,
            "component_changes_after_initial_usd": changes,
        }
    return out


def run():
    protocol, inputs, implementation = checked_inputs(True)
    books = initial_books(protocol, inputs)
    marks, events, dates = input_tape(protocol)
    histories, flows, drawdown, stops = hold(books, marks, events, dates)
    comparison = contrasts(histories)
    complete = not stops
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "status": "complete" if complete else "blocked_input",
        "common_prefix_end": dates[len(next(iter(histories.values()))) - 1],
        "terminal_signal": dates[-1],
        "stops": stops,
        "daily": histories,
        "cash_and_corporate_actions": flows,
        "maximum_observed_drawdown_since_initial": drawdown,
        "contrasts": comparison,
        "candidate_positive_at_terminal": comparison["candidate_minus_matched_control"][
            "last_common_nav_delta_usd"
        ]
        > 0
        if complete
        else None,
        "scope": "Условное удержание без новых заявок и комиссий, не годовой риск стратегии",
    }


def self_test():
    days = [date(2021, 4, 1), date(2021, 4, 2), date(2021, 4, 5)]
    index = pd.MultiIndex.from_tuples([(str(day), "A") for day in days])
    marks = pd.DataFrame({"nominal_close_candidate_usd": [10, 10, 11]}, index=index)
    book = {
        "positions": {"A": D(2)},
        "cash": D(80),
        "sales": {days[1]: [{"net_sale_receivable_usd": "2"}]},
        "claims": [
            {
                "security_id": "A",
                "payable_on": days[2],
                "receivable_usd": D(1),
                "origin": "initial",
            }
        ],
        "initial": {
            "nav_usd": D(103),
            "settled_cash_usd": D(80),
            "unsettled_sales_usd": D(2),
            "dividend_receivables_usd": D(1),
            "marked_positions_usd": D(20),
        },
    }
    books = {name: deepcopy(book) for name in BRANCHES}
    action = SimpleNamespace(
        cash_failure=False,
        basis_failure=False,
        split_ratio=1,
        cash_usd=0.5,
        event_type="dividends",
        event_status="cash_amount_and_payable_supported",
        payable_on=days[2],
    )
    histories, flows, _, stops = hold(books, marks, {days[1]: {"A": action}}, days)
    assert not stops and histories["candidate"][-1]["nav_usd"] == D(106)
    assert histories["candidate"][-1]["settled_cash_usd"] == D(84)
    assert [row["type"] for row in flows["candidate"]] == [
        "sale_release",
        "dividend",
        "dividend_payment",
    ]
    action.cash_failure = True
    blocked, _, _, stops = hold(books, marks, {days[1]: {"A": action}}, days)
    assert len(blocked["candidate"]) == 1 and stops["candidate"]["held_lots"] == D(2)
    assert all(
        value["last_common_nav_delta_usd"] == 0 for value in contrasts(blocked).values()
    )
    print("synthetic: settlement, initial/new dividends, NAV and common stop OK")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.preflight:
        protocol, inputs, implementation = checked_inputs(False)
        books = initial_books(protocol, inputs)
        marks, _, dates = input_tape(protocol)
        initial_check(books, marks, dates[0])
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "implementation_sha256": implementation,
                    "initial_close": str(dates[0]),
                    "terminal_signal": str(dates[-1]),
                    "sessions": len(dates) - 1,
                    "initial_books_verified": sorted(books),
                },
                ensure_ascii=False,
            )
        )
        return
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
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
