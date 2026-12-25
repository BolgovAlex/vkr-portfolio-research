"""Собрать проверку FE и изолированные коэффициенты DTE."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r34.results.sol_2 import inputs


def control_provider(expected):
    """Авторский поставщик на одном документе. Ничего не читает с диска."""
    def provide(slot, date, source_day, source_sha256):
        if (date != "2020-03-13" or slot["path"] != "nominal" or slot["authorization"] != "NOT_GRANTED"
                or {"7": "H", "8": "B", "9": "M"}.get(slot["slot"]) != slot["model"]
                or source_sha256 != expected or inputs.digest(source_day) != expected):
            raise ValueError("invalid_control_input")
        document = json.loads(source_day)
        event, = document["events"]
        if ((document["signal"], document["date"]) != (slot["signal"], date)
                or (event["signal"], event["date"], event["usability"]) != (slot["signal"], date, "STOP")):
            raise ValueError("invalid_control_event")
        terms = dict(signal=slot["signal"], date=date, authorization=slot["authorization"], scope="SOURCE",
                     complete=True, terms=[])
        return dict(terms=json.dumps(terms, sort_keys=True, separators=(",", ":")).encode(),
                    blocked=[(event["security_id"], event["event_type"])])
    return provide


def check_books():
    from research.hq_reviews.r34.boundary import prepare
    from research.hq_reviews.r34.results.sol_2 import fe
    from research.hq_reviews.r34.results.sol_2.exposure import DTE

    ledger = fe.ledger
    sessions = inputs.rows(inputs.HQ / "r25/inputs/sessions.csv")
    calendar = ledger.Calendar((inputs.SIGNAL, *(r["date"] for r in sessions if r["signal"] == inputs.SIGNAL)), {})
    next_rows = inputs.rows(inputs.R34 / "next.csv")
    exits = inputs.rows(inputs.R34 / "exits.csv")
    verified, gate = [], []
    for model in inputs.MODELS:
        ref = inputs.one(next_rows, model=model, signal=inputs.SIGNAL)
        slot, handoff, bound = prepare(model)
        account = inputs.read(inputs.R34 / f"{model}.account.json")
        queue = inputs.read(inputs.R34 / f"{model}.queue.json")
        state = ledger.restore(json.loads(account), None, expected_sha256=ref["snapshot_sha256"])
        data = bound.packet.files
        amounts = inputs.one(inputs.csv_rows(data["state.csv"]), model=model, signal=inputs.SIGNAL)
        dte = inputs.one(inputs.csv_rows(data["holdings.csv"]), model=model, signal=inputs.SIGNAL, security_id=DTE)
        exit_row = inputs.one(exits, model=model, signal=inputs.SIGNAL, security_id=DTE)
        hashes = dict(account_sha256=inputs.digest(account), snapshot_sha256=ledger.snapshot(state)["sha256"],
                      queue_sha256=inputs.digest(queue), inventory_sha256=inputs.digest(handoff.inventory),
                      forecast_sha256=inputs.digest(data["forecast.json"]),
                      packet_lock_sha256=inputs.digest(bound.packet.lock))
        if (any(value != ref[name] for name, value in hashes.items())
                or slot["execution"] != calendar.next_open(state.as_of)
                or len(data) != 4 or state.model != model or state.cash != ledger.money(amounts["settled_usd"])
                or int(dte["held_shares"]) != dict(state.positions)[DTE]
                or dte["held_shares"] != exit_row["shares"]):
            raise ValueError(f"unverified_book: {model}")
        verified.append(dict(model=model, signal=state.as_of, slot=slot["slot"], settled_usd=ledger.text(state.cash),
                             dte_shares_at_signal=dte["held_shares"], **hashes, authorization=slot["authorization"]))
        gate.append(fe.inspect_due(state, json.loads(queue), calendar))
    return verified, gate


def build(output):
    inputs.verify()
    from research.hq_reviews.r34 import march
    from research.hq_reviews.r34.ledger import emit
    from research.hq_reviews.r34.results.sol_2.exposure import DAY, DTE, assess

    books, gate = check_books()
    day = inputs.one(inputs.rows(inputs.R34 / "march.csv"), signal=inputs.SIGNAL, date=DAY)
    raw, = [data for date, data in march.sources() if date == DAY]
    provider = control_provider(day["source_sha256"])
    exposure = []
    exits = inputs.rows(inputs.R34 / "exits.csv")
    for model in inputs.MODELS:
        initial = inputs.one(exits, model=model, signal=inputs.SIGNAL, security_id=DTE)
        for sold in (*range(int(initial["shares"]) + 1), None):
            exposure.append(assess(model, sold, raw, day["source_sha256"], provider))
    if any(row["provider_status"] != "PASS" for row in exposure):
        raise ValueError("control_provider_failed")

    output.mkdir(parents=True)
    emit(output / "inputs.csv", books)
    emit(output / "fe.csv", gate)
    emit(output / "exposure.csv", exposure)
    totals = Counter(row["dte_valuation"] for row in exposure)
    summary = dict(
        revision=inputs.pins()["revision"], binding="PASS", authorization="NOT_GRANTED",
        last_close=inputs.SIGNAL, first_live_session="STOP",
        ledger_reason="unproved_due_payment", terra_b_reason="overdue_open_right",
        actual_credit="UNKNOWN", cash_available="UNKNOWN", dte_price="UNKNOWN", dte_source="STOP",
        dte_rate="UNKNOWN", dte_cases=len(exposure), zero_dte_cases=totals["INDEPENDENT_AT_ZERO"],
        dte_undetermined_cases=totals["UNKNOWN"], unknown_reduction_cases=sum(
            row["sold_shares"] == "UNKNOWN" for row in exposure),
        searches=0, trades=0, accounts_advanced=0, annual_risk="NOT_RUN",
    )
    (output / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "output.sha256").write_text(
        "".join(f"{inputs.digest(path.read_bytes())}  {path.name}\n" for path in sorted(output.iterdir())),
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.root.resolve() != inputs.ROOT:
        parser.error("root должен указывать на этот клон")
    destination = args.output.resolve()
    os.chdir(inputs.ROOT)
    result = build(destination)
    print(f"PASS: три снимка, {result['dte_cases']} вариантов DTE, проход 02.03 STOP")
