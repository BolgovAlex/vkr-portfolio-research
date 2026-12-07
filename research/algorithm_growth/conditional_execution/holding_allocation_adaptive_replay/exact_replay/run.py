"""Три книги с точным поиском покупок на денежном префиксе P19."""

import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
from functools import partial
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from .. import policy
from .. import run as p19
from ..exact_search import search

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "dc122d3bb64b1acd57defcbbb57a97b9b0244ef26c9e0ec157fe0866f427c2eb"
P19_DECIDE = policy.decide


def checked_inputs():
    source = (HERE / "implementation.json").read_bytes()
    implementation = json.loads(source)
    assert set(implementation) == {"protocol.json", "run.py"}
    for name, digest in implementation.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    inputs = {
        name: p19.second.checked_json(HERE.parent / name, digest)
        if name.endswith(".json")
        else p19.settlement.checked_bytes(HERE.parent / name, digest)
        for name, digest in protocol["inputs_sha256"].items()
    }
    assert inputs["exact_search/result.json"][
        "selected_distinct_packet_passed_full_book_m05"
    ]
    assert (
        inputs["exact_search/independent_result.json"]["result_sha256"]
        == protocol["inputs_sha256"]["exact_search/result.json"]
    )
    assert inputs["protocol.json"]["branches"] == {
        name: ["group" if rule == "exact" else rule for rule in rules]
        for name, rules in protocol["branches"].items()
    }
    return inputs, sha256(source).hexdigest()


def decide(
    gate,
    context,
    profile,
    config,
    held,
    prices,
    nav,
    cash,
    fee,
    band,
    seed,
    native,
    use_group,
    settings,
):
    args = (
        gate,
        context,
        profile,
        config,
        held,
        prices,
        nav,
        cash,
        fee,
        band,
        seed,
        native,
        use_group,
        settings,
    )
    if not use_group:
        return P19_DECIDE(*args)
    with patch.multiple(
        p19.group,
        group_mixtures=search.group_mixtures,
        choose_pairs=partial(search.choose_pairs, cash_limit=cash),
    ):
        return P19_DECIDE(*args)


def before_event(book, ex):
    return {
        "daily": [row for row in book["daily"] if row["date"] < ex],
        "fills": [row for row in book["fills"] if row[0] < ex],
        "decisions": {
            day: decision
            for day, decision in book["decisions"].items()
            if date.fromisoformat(day) < ex
        },
        "execution": {
            day: batch
            for day, batch in book["execution"].items()
            if date.fromisoformat(day) < ex
        },
        "checkpoints": {
            day: point
            for day, point in book["checkpoints"].items()
            if date.fromisoformat(day) < ex
        },
        "dated_rights": [row for row in book["dated_rights"] if row["date"] < ex],
    }


def verify_before_dvn(books, correction, original):
    event = correction["event"]
    ex = date.fromisoformat(event["ex_date"])
    key = event["security_id"]
    receipts = {}
    for arm, book in books.items():
        previous = original["books"][arm]
        before = before_event(previous, ex)
        assert before_event(book, ex) == before
        lots = sum(
            (Decimal(fill[2]) for fill in before["fills"] if fill[1] == key),
            Decimal(0),
        )
        raw_stop = previous["engine"]["unknown"]
        dvn_stop = bool(
            raw_stop
            and raw_stop["day"] == str(ex)
            and (
                raw_stop["key"] == key
                or key in raw_stop.get("pending_unknown_events", {})
            )
        )
        if not raw_stop or raw_stop["day"] >= str(ex):
            assert dvn_stop == (lots > 0)
        rights = [
            row
            for row in book["dated_rights"]
            if row["security_id"] == key and row["date"] == ex
        ]
        if not book["engine"]["unknown"]:
            assert len(rights) == int(lots > 0)
        if rights:
            right = rights[0]
            assert Decimal(right["opening_lots"]) == lots
            assert Decimal(right["cash_per_share_usd"]) == Decimal(
                event["cash_per_share_usd"]
            )
            assert right["payable_on"] == date.fromisoformat(event["payable_on"])
        receipts[arm] = {
            "daily_marks": len(before["daily"]),
            "fills": len(before["fills"]),
            "other_rights_before_ex": len(before["dated_rights"]),
            "batches": len(before["decisions"]),
            "dvn_open_lots": lots,
            "stopped_on_dvn_without_amendment": dvn_stop,
        }
    return receipts


def run():
    inputs, code_digest = checked_inputs()
    amendment, _ = p19.load_dvn_cash()
    with patch.object(policy, "decide", decide):
        original = p19.run()
        with patch.multiple(
            p19,
            load_dvn_cash=lambda: (amendment, original),
            verify_prefix_before_amendment=verify_before_dvn,
        ):
            result = p19.run(dvn_cash=True)

    p21 = inputs["exact_search/result.json"]
    market = inputs["protocol.json"]["market"]
    first, second = market["first_signal"], market["second_signal"]
    for arm in ("group_repeat", "group_first"):
        book = result["books"][arm]
        first_execution = book["execution"][first]
        assert [
            [row["security_id"], str(row["lots"]), str(row["limit_usd"])]
            for row in first_execution["orders"]
        ] == p21["result_orders"]
        assert book["decisions"][first]["policy_group_selection"] == p21["enumeration"]
    registered_control = inputs["result_dvn.json"]
    assert (
        p19.settlement.plain(result["books"]["reference"])
        == registered_control["books"]["reference"]
    )
    assert result["scenarios"] == registered_control["scenarios"]
    assert result["trading_dates"] == registered_control["trading_dates"]
    if result["status"] == "complete":
        assert (
            result["books"]["group_first"]["decisions"][second]["requested_rule"]
            == "reference"
        )
        assert (
            result["books"]["group_repeat"]["decisions"][second]["requested_rule"]
            == "group"
        )
        if result["positive_repeat_effect_this_prefix"]:
            assert not result["second_fills_equal_for_fixed_first_package"]
    return {
        **result,
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": code_digest,
        "parent_protocol_sha256": result["protocol_sha256"],
        "uncorrected_status": original["status"],
        "uncorrected_stops": original.get("stops", {}),
        "unchanged_reference_book": True,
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
