"""Clearly synthetic dividend example; emits actual states and journal entries."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from enum import Enum
import json
from pathlib import Path

from corporate_events import (
    DataMode, DividendEntitlement, Evidence, EvidenceStatus, Instrument,
    InsufficientCash, Ledger, Moment, PayClaim, Phase, Price, PriceBasis,
    SetMark, Trade, UnitMode,
)


def serializable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(type(value).__name__)


def run_demo() -> dict:
    evidence = Evidence(EvidenceStatus.SYNTHETIC, "Synthetic demo only; not AAPL/PFE market observations")
    security = "SYN:DEMO:COMMON"
    ledger = Ledger(
        [Instrument(security, "DEMO")], cash="0", positions={security: "10"},
        marks={security: Price("100", PriceBasis.NOMINAL, evidence)},
        selection_universe={security}, unit_mode=UnitMode.NOMINAL,
        data_mode=DataMode.SYNTHETIC,
    )
    snapshots = []

    def record(label):
        snapshots.append({"stage": label, "state": asdict(ledger.state), "valuation": asdict(ledger.valuation(allow_incomplete=True)), "diagnostic_snapshot_only": True})

    record("initial")
    ledger.apply(DividendEntitlement(event_id="SYN:DIV:1", when=Moment("2020-01-02", Phase.BEFORE_OPEN), evidence=evidence, instrument_id=security, amount_per_nominal_share="10", pay_date="2020-01-06", claim_id="SYN:DIV:CLAIM:1"))
    record("entitlement_without_new_ex_price")
    ledger.apply(SetMark(event_id="SYN:MARK:EX", when=Moment("2020-01-02", Phase.MARK), evidence=evidence, instrument_id=security, price=Price("90", PriceBasis.NOMINAL, evidence)))
    record("new_ex_price")
    try:
        ledger.apply(Trade(event_id="SYN:BUY:TOO_EARLY", when=Moment("2020-01-02", Phase.TRADE), evidence=evidence, instrument_id=security, quantity="1", price=Price("90", PriceBasis.NOMINAL, evidence, executable=True), fee="1"))
    except InsufficientCash as exc:
        rejection = {"exception": type(exc).__name__, "message": str(exc)}
    else:
        raise AssertionError("Unpaid dividend incorrectly financed a purchase")
    record("rejected_purchase_did_not_change_state")
    ledger.apply(PayClaim(event_id="SYN:DIV:1", when=Moment("2020-01-06", Phase.PAYMENT), evidence=evidence, claim_id="SYN:DIV:CLAIM:1"))
    record("cash_received")
    ledger.apply(Trade(event_id="SYN:REINVEST:1", when=Moment("2020-01-07", Phase.TRADE), evidence=evidence, instrument_id=security, quantity="1", price=Price("90", PriceBasis.NOMINAL, evidence, executable=True), fee="1"))
    record("separate_reinvestment")
    return {"data_kind": "synthetic", "synthetic_prices_and_cash": True, "historical_strategy": False, "snapshots": snapshots, "rejected_attempt": rejection, "journal": [asdict(entry) for entry in ledger.journal]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rendered = json.dumps(run_demo(), ensure_ascii=False, indent=2, default=serializable) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
