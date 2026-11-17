"""Adversarial economic reproducers, not a historical trading simulation.

All inputs are synthetic, including inputs testing HISTORICAL metadata checks.
Run against an archived module with --module-directory, or against current core.
Numbers in the report are observations, not expected values generated for tests.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
import hashlib
import json
from pathlib import Path
import sys


def serialize(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(type(value).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module-directory", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.module_directory.resolve()))
    import corporate_events as ce

    evidence = ce.Evidence(ce.EvidenceStatus.SYNTHETIC, "Independent audit: all numbers synthetic")
    def price(value, rights=False):
        return ce.Price(value, ce.PriceBasis.NOMINAL, evidence, includes_rights=rights, executable=True)
    def moment(day, phase, sequence=0):
        return ce.Moment(day, phase, sequence)
    def ledger(q="10", cash="0", mark="100"):
        return ce.Ledger(
            [ce.Instrument("parent", "X"), ce.Instrument("child", "Y")],
            cash=cash, positions={"parent": q}, marks={"parent": price(mark)},
            selection_universe={"parent"},
        )
    def observe(instance):
        try:
            valuation = asdict(instance.valuation())
        except ce.LedgerError as error:
            valuation = {"blocked": type(error).__name__, "message": str(error)}
        return {"cash": instance.state.cash, "positions": instance.state.positions, "valuation": valuation}
    def attempt(instance, action):
        before = instance.state
        try:
            instance.apply(action)
            outcome = {"status": "accepted"}
        except ce.LedgerError as error:
            outcome = {"status": "rejected", "exception": type(error).__name__, "message": str(error), "state_unchanged": before == instance.state}
        return {**outcome, "after": observe(instance)}

    cases = []
    instance = ledger(q="100", cash="100", mark="50")
    instance.apply(ce.SpinOff(
        event_id="spin", when=moment("2030-01-02", ce.Phase.BEFORE_OPEN), evidence=evidence,
        parent_id="parent", child_id="child", ratio="0.125", ex_date="2030-01-02",
        parent_ex_price=price("45"), child_price=price("40"),
    ))
    cases.append({"id": "A01_trade_with_unknown_fraction", "economic_requirement": "An unvalued material claim must block strategy trading", "before": observe(instance), "attempt": attempt(instance, ce.Trade(event_id="buy", when=moment("2030-01-02", ce.Phase.TRADE), evidence=evidence, instrument_id="parent", quantity="1", price=price("45")))})

    instance = ledger()
    instance.apply(ce.DividendEntitlement(event_id="div", when=moment("2030-01-02", ce.Phase.BEFORE_OPEN), evidence=evidence, instrument_id="parent", amount_per_nominal_share="10", pay_date="2030-01-03", claim_id="d"))
    cases.append({"id": "A02_dividend_cum_mark_double_count", "economic_requirement": "A mark explicitly including a detached dividend must be rejected", "attempt": attempt(instance, ce.SetMark(event_id="bad-cum", when=moment("2030-01-02", ce.Phase.MARK), evidence=evidence, instrument_id="parent", price=price("100", True)))})

    instance = ledger(q="0", cash="100")
    instance.apply(ce.DividendEntitlement(event_id="div", when=moment("2030-01-02", ce.Phase.BEFORE_OPEN), evidence=evidence, instrument_id="parent", amount_per_nominal_share="10", pay_date="2030-01-03", claim_id="d"))
    cases.append({"id": "A03_ex_buyer_inherits_stale_cum_mark", "economic_requirement": "An ex-date buyer must not inherit the old cum-dividend valuation", "attempt": attempt(instance, ce.Trade(event_id="buy-on-ex", when=moment("2030-01-02", ce.Phase.TRADE), evidence=evidence, instrument_id="parent", quantity="1", price=price("90")))})

    old = moment("2030-01-01", ce.Phase.MARK)
    historical_test = ce.Evidence(ce.EvidenceStatus.VERIFIED, "Synthetic fixture exercising historical metadata", available_at=old)
    old_price = ce.Price("100", ce.PriceBasis.NOMINAL, historical_test, observed_at=old, executable=True)
    instance = ce.Ledger([ce.Instrument("parent", "X")], cash="0", positions={"parent": "10"}, marks={"parent": old_price}, data_mode=ce.DataMode.HISTORICAL, as_of=moment("2030-01-01", ce.Phase.PAYMENT))
    split_kwargs = dict(event_id="split", when=moment("2030-01-02", ce.Phase.BEFORE_OPEN), evidence=historical_test, instrument_id="parent", ratio="2")
    if "trading_effective_date" in ce.Split.__dataclass_fields__:
        split_kwargs["trading_effective_date"] = "2030-01-02"
    instance.apply(ce.Split(**split_kwargs))
    cases.append({"id": "A04_pre_split_nominal_price_reintroduced", "economic_requirement": "Pre-split nominal quotes cannot revalue post-split shares without conversion", "before": observe(instance), "attempt": attempt(instance, ce.SetMark(event_id="oldquote-after-split", when=moment("2030-01-02", ce.Phase.MARK), evidence=historical_test, instrument_id="parent", price=old_price))})

    report = {
        "audit_kind": "independent_adversarial_economic_reproduction",
        "all_market_inputs_synthetic": True,
        "historical_portfolio_tested": False,
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "module_sha256": hashlib.sha256(Path(ce.__file__).read_bytes()).hexdigest(),
        "cases": cases,
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2, default=serialize) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
