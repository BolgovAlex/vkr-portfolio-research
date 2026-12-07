"""Продолжение P31 с признанием подтвержденного денежного статуса исходной ленты."""

import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import InvalidOperation, localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from ..hold_matched_positions import run as p31

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "89d3a28bbf4d2c9b4677504d497d6934fa5b8956e7be88ac1bc68a8c0a6fcf1f"
SOURCE_STATUS = "primary_cash_and_cta_supported_price_basis"
ADAPTER_STATUS = "cash_amount_and_payable_supported"


def checked_inputs(require_implementation):
    path = HERE / "implementation.json"
    lock = path.read_bytes() if path.exists() else None
    if lock is None:
        assert not require_implementation
    else:
        files = json.loads(lock)
        assert set(files) == {"protocol.json", "run.py"}
        for name, digest in files.items():
            p31.p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p31.p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p31.p19.settlement.checked_bytes(HERE.parent / name, digest)
    for name, digest in protocol.get("workspace_sha256", {}).items():
        p31.p19.settlement.checked_bytes(p31.p19.ROOT / name, digest)
    assert (
        protocol["source_status"] == SOURCE_STATUS
        and protocol["normalized_status"] == ADAPTER_STATUS
    )
    independent = p31.p19.second.checked_json(
        HERE.parent / "hold_matched_positions/independent_result.json",
        protocol["inputs_sha256"]["hold_matched_positions/independent_result.json"],
    )
    assert (
        independent["result_sha256"]
        == protocol["inputs_sha256"]["hold_matched_positions/result.json"]
    )
    assert independent["status"] == "blocked_input"
    parent, inputs, _ = p31.checked_inputs(True)
    source = p31.p19.second.checked_json(
        HERE.parent / "hold_matched_positions/result.json",
        protocol["inputs_sha256"]["hold_matched_positions/result.json"],
    )
    assert source["status"] == "blocked_input"
    return (
        protocol,
        parent,
        inputs,
        source,
        None if lock is None else sha256(lock).hexdigest(),
    )


def supported_action(day, action):
    """Разрешить только исходный подтвержденный статус без изменения данных права."""
    try:
        if (
            action.event_status != SOURCE_STATUS
            or action.event_type != "dividends"
            or action.cash_failure
            or action.basis_failure
            or D(str(action.split_ratio)) != 1
        ):
            return False
        cash = D(str(action.cash_usd))
        if not cash.is_finite() or cash <= 0 or pd.isna(action.payable_on):
            return False
        return pd.Timestamp(action.payable_on).date() >= day
    except (InvalidOperation, TypeError, ValueError, AttributeError):
        return False


def adapted_action(action):
    """Локальная копия меняет только статус для узкого интерфейса P31."""
    return action._replace(event_status=ADAPTER_STATUS)


def preflight(protocol, parent, inputs, source):
    books = p31.initial_books(parent, inputs)
    marks, events, dates = p31.input_tape(parent)
    original_stops = source["stops"]
    assert set(original_stops) == set(p31.BRANCHES)
    identity = {(row["date"], row["security_id"]) for row in original_stops.values()}
    assert len(identity) == 1
    day_text, key = next(iter(identity))
    day = date.fromisoformat(day_text)
    action = events[day][key]
    expected = protocol["expected_first"]
    assert day_text == expected["date"] and key == expected["security_id"]
    assert action.event_type == expected["event_type"]
    assert D(str(action.cash_usd)) == D(expected["cash_per_share_usd"])
    assert pd.Timestamp(action.payable_on).date().isoformat() == expected["payable_on"]
    assert D(str(action.split_ratio)) == D(expected["split_ratio"])
    assert all(
        D(row["held_lots"]) == D(expected["held_lots_per_book"])
        for row in original_stops.values()
    )
    assert supported_action(day, action)
    adapted = adapted_action(action)
    assert (
        action.event_status == SOURCE_STATUS and adapted.event_status == ADAPTER_STATUS
    )
    assert adapted._replace(event_status=SOURCE_STATUS) == action
    before = [item for item in dates if item <= day]
    histories, flows, _, stops = p31.hold(books, marks, events, before)
    plain = p31.p19.settlement.plain
    assert plain(histories) == source["daily"]
    assert plain(flows) == source["cash_and_corporate_actions"]
    assert plain(stops) == original_stops
    assert plain(p31.contrasts(histories)) == source["contrasts"]
    for name in p31.BRANCHES:
        assert histories[name][-1]["positions"][key] == D(
            original_stops[name]["held_lots"]
        )
    return (
        books,
        marks,
        events,
        dates,
        {
            "date": day,
            "security_id": key,
            "event_type": action.event_type,
            "event_evidence": action.event_evidence,
            "source_status": action.event_status,
            "adapter_status": adapted.event_status,
            "cash_per_share_usd": D(str(action.cash_usd)),
            "payable_on": pd.Timestamp(action.payable_on).date(),
            "split_ratio": D(str(action.split_ratio)),
            "basis_failure": bool(action.basis_failure),
            "cash_failure": bool(action.cash_failure),
            "status_only_changed": True,
        },
    )


def run():
    protocol, parent, inputs, source, implementation = checked_inputs(True)
    books, marks, events, dates, proof = preflight(protocol, parent, inputs, source)
    original = p31.actions_for_day
    seen = {}

    def actions_for_day(day, book, marks_arg, events_arg):
        day_events = events_arg.get(day, {})
        translated = dict(day_events)
        for key, action in day_events.items():
            if key in book["positions"] and supported_action(day, action):
                translated[key] = adapted_action(action)
                seen[(day, key)] = {
                    "date": day,
                    "security_id": key,
                    "event_type": action.event_type,
                    "event_evidence": action.event_evidence,
                    "source_status": action.event_status,
                    "adapter_status": ADAPTER_STATUS,
                    "cash_per_share_usd": D(str(action.cash_usd)),
                    "payable_on": pd.Timestamp(action.payable_on).date(),
                    "split_ratio": D(str(action.split_ratio)),
                    "basis_failure": bool(action.basis_failure),
                    "cash_failure": bool(action.cash_failure),
                    "status_only_changed": True,
                }
        overlay = {day: translated}
        return original(day, book, marks_arg, overlay)

    with patch.object(p31, "actions_for_day", actions_for_day):
        histories, flows, drawdown, stops = p31.hold(books, marks, events, dates)
    plain = p31.p19.settlement.plain
    boundary = date.fromisoformat(source["common_prefix_end"])
    for name in p31.BRANCHES:
        assert (
            plain([row for row in histories[name] if row["date"] <= boundary])
            == source["daily"][name]
        )
        assert (
            plain([row for row in flows[name] if row["date"] <= boundary])
            == source["cash_and_corporate_actions"][name]
        )
    assert seen[(proof["date"], proof["security_id"])] == proof
    provenance = []
    for (day, key), row in sorted(seen.items()):
        posted = {
            name: [
                x
                for x in flows[name]
                if x["type"] == "dividend"
                and x["date"] == day
                and x["security_id"] == key
            ]
            for name in p31.BRANCHES
        }
        provenance.append(
            {
                **row,
                "posted_lots": {
                    name: entries[0]["opening_lots"]
                    for name, entries in posted.items()
                    if entries
                },
                "posted_receivable_usd": {
                    name: entries[0]["receivable_usd"]
                    for name, entries in posted.items()
                    if entries
                },
            }
        )
    if histories[p31.BRANCHES[0]][-1]["date"] >= proof["date"]:
        for name in p31.BRANCHES:
            posted = [
                row
                for row in flows[name]
                if row["type"] == "dividend"
                and row["date"] == proof["date"]
                and row["security_id"] == proof["security_id"]
            ]
            assert len(posted) == 1 and posted[0]["receivable_usd"] == D("0.52")
            assert not any(
                row["type"] == "dividend_payment"
                and any(
                    item["security_id"] == proof["security_id"]
                    and str(item["ex_date"]) == str(proof["date"])
                    for item in row["items"]
                )
                for row in flows[name]
            )
    contrasts = p31.contrasts(histories)
    end = histories[p31.BRANCHES[0]][-1]["date"]
    complete = not stops and end == dates[-1]
    return {
        "status": "complete" if complete else "blocked_input",
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "common_prefix_end": end,
        "terminal_signal": dates[-1],
        "original_prefix_matches_p31": True,
        "adapter_provenance": provenance,
        "stops": stops,
        "daily": histories,
        "cash_and_corporate_actions": flows,
        "maximum_observed_drawdown_since_initial": drawdown,
        "contrasts": contrasts,
        "candidate_positive_at_terminal": contrasts["candidate_minus_matched_control"][
            "last_common_nav_delta_usd"
        ]
        > 0
        if complete
        else None,
        "scope": "Условное удержание без новых заявок и комиссий, не годовой риск стратегии",
    }


def self_test():
    from collections import namedtuple

    Event = namedtuple(
        "Event",
        "event_status event_type cash_failure basis_failure split_ratio cash_usd payable_on",
    )
    day = date(2021, 4, 8)
    event = Event(SOURCE_STATUS, "dividends", False, False, 1, 0.52, date(2021, 5, 3))
    assert supported_action(day, event)
    corrected = adapted_action(event)
    assert (
        corrected.event_status == ADAPTER_STATUS
        and corrected._replace(event_status=SOURCE_STATUS) == event
    )
    for item in (
        event._replace(cash_failure=True),
        event._replace(basis_failure=True),
        event._replace(split_ratio=2),
        event._replace(cash_usd=0),
        event._replace(payable_on=None),
        event._replace(event_status="unknown"),
    ):
        assert not supported_action(day, item)
    print("synthetic: supported cash is preserved, invalid or unknown rights rejected")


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
        protocol, parent, inputs, source, implementation = checked_inputs(False)
        _, _, _, dates, proof = preflight(protocol, parent, inputs, source)
        print(
            json.dumps(
                p31.p19.settlement.plain(
                    {
                        "protocol_sha256": PROTOCOL_SHA256,
                        "implementation_sha256": implementation,
                        "original_prefix_matches_p31": True,
                        "source_event": proof,
                        "terminal_signal": dates[-1],
                    }
                ),
                ensure_ascii=False,
            )
        )
        return
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        result = run()
    body = (
        json.dumps(
            p31.p19.settlement.plain(result),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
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
