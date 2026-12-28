"""Eight economic controls with independently authored literal oracles.

The expected states are loaded from fixtures/control_cases.json. They were
hand-calculated and frozen before the implementation was inspected.
Frozen final oracle SHA256 (unchanged by the v2 audit):
6ecd243daef7c4822cf09a74deed881e88176fe20d69219fdb925e5aad700d40

All prices, fees, event ratios and schedules here are synthetic.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
import unittest

from corporate_events import (
    ConfirmClaim,
    DataMode,
    DividendEntitlement,
    DuplicateEvent,
    Evidence,
    EvidenceStatus,
    InsufficientCash,
    Instrument,
    Ledger,
    LedgerError,
    Moment,
    PayClaim,
    PaymentNotDue,
    Phase,
    Price,
    PriceBasis,
    ReleaseShares,
    SetMark,
    SpinOff,
    Split,
    TimeOrderError,
    Trade,
    UnitMode,
    UnavailableSale,
    UnknownClaimAmount,
)


FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "control_cases.json"
with FIXTURE_PATH.open(encoding="utf-8") as _source:
    _document = json.load(_source)
CASES = {item["id"]: item for item in _document["cases"]}

ZERO = Decimal("0")
ONE = Decimal("1")


def expected(value: str) -> Decimal:
    """Parse a literal oracle; never derive it by calling the tested module."""
    return Decimal(value)


def moment(day: str, phase: Phase, sequence: int = 0) -> Moment:
    return Moment(day, phase, sequence)


def evidence(case_id: str) -> Evidence:
    return Evidence(
        EvidenceStatus.SYNTHETIC,
        "synthetic-control-fixture:" + case_id,
        available_at=moment("2020-01-01", Phase.BEFORE_OPEN),
    )


def price(
    value: str,
    case_id: str,
    *,
    normalized: bool = False,
    includes_rights: bool = False,
) -> Price:
    return Price(
        value,
        PriceBasis.NORMALIZED if normalized else PriceBasis.NOMINAL,
        evidence(case_id),
        includes_rights=includes_rights,
        executable=True,  # explicitly permitted synthetic fills in these fixtures
    )


class CorporateEventControlCases(unittest.TestCase):
    """Each test protects economic quantities and cash, not only code paths."""

    def _assert_nav(self, ledger: Ledger, total: str | None, known: str | None = None) -> None:
        value = ledger.valuation(allow_incomplete=total is None)
        if total is None:
            self.assertIsNone(value.total)
            self.assertTrue(value.unknown_components)
        else:
            self.assertEqual(value.total, expected(total))
            self.assertFalse(value.unknown_components)
        if known is not None:
            self.assertEqual(value.known_subtotal, expected(known))

    def _assert_unchanged(self, ledger: Ledger, state, journal) -> None:
        self.assertEqual(ledger.state, state)
        self.assertEqual(ledger.journal, journal)

    def _split_ledger(self, case_id: str) -> Ledger:
        inp = CASES[case_id]["input"]
        normalized = inp["unit_mode"] == "NORMALIZED"
        return Ledger(
            [Instrument(inp["instrument_id"], "SYNTHETIC-A")],
            cash=inp["cash"],
            positions={inp["instrument_id"]: inp["quantity"]},
            sellable={inp["instrument_id"]: inp["sellable"]},
            marks={inp["instrument_id"]: price(inp["mark"], case_id, normalized=normalized)},
            unit_scales={inp["instrument_id"]: inp["unit_scale"]},
            selection_universe={inp["instrument_id"]},
            unit_mode=UnitMode.NORMALIZED if normalized else UnitMode.NOMINAL,
            data_mode=DataMode.SYNTHETIC,
            as_of=moment("2020-01-01", Phase.BEFORE_OPEN),
        )

    def _assert_split_state(self, ledger: Ledger, oracle: dict) -> None:
        state = ledger.state
        self.assertEqual(state.positions["SYN-A"], expected(oracle["quantity"]))
        self.assertEqual(state.sellable["SYN-A"], expected(oracle["sellable"]))
        self.assertEqual(state.marks["SYN-A"].value, expected(oracle["mark"]))
        self.assertEqual(state.cash, expected(oracle["cash"]))
        if "unit_scale" in oracle:
            self.assertEqual(state.unit_scales["SYN-A"], expected(oracle["unit_scale"]))
        if "nominal_quantity" in oracle:
            # Actual-coordinate conversion, compared to an independent constant.
            actual_nominal = state.positions["SYN-A"] / state.unit_scales["SYN-A"]
            self.assertEqual(actual_nominal, expected(oracle["nominal_quantity"]))
        self._assert_nav(ledger, oracle["nav"])

    def _distribution_ledger(self, case_id: str, canonical_event_id: str) -> Ledger:
        inp = CASES[case_id]["input"]
        ledger = Ledger(
            [
                Instrument(inp["parent_id"], "SYNTHETIC-PARENT"),
                Instrument(inp["child_id"], "SYNTHETIC-CHILD"),
            ],
            cash=inp["cash"],
            positions={inp["parent_id"]: inp["parent_quantity"]},
            sellable={inp["parent_id"]: inp["parent_sellable"]},
            marks={
                inp["parent_id"]: price(
                    inp["parent_cum_mark"], case_id, includes_rights=True
                )
            },
            selection_universe={inp["parent_id"]},
            data_mode=DataMode.SYNTHETIC,
            as_of=moment("2020-01-01", Phase.BEFORE_OPEN),
        )
        self._assert_nav(ledger, CASES[case_id]["expected_initial"]["nav"])
        ledger.apply(
            SpinOff(
                event_id=canonical_event_id,
                when=moment("2020-01-02", Phase.BEFORE_OPEN),
                evidence=evidence(case_id),
                parent_id=inp["parent_id"],
                child_id=inp["child_id"],
                ratio=inp["ratio"],
                parent_ex_price=price(inp["parent_ex_mark"], case_id),
                child_price=price(inp["child_mark"], case_id),
                fraction_claim_id="FRACTION-" + canonical_event_id,
                delivered=False,
                ex_date="2020-01-02",
                legal_distribution_date="2020-01-01",
            )
        )
        return ledger

    def test_01_split_nominal_preserves_value_and_cash(self) -> None:
        case_id = "C01_nominal_split"
        case = CASES[case_id]
        ledger = self._split_ledger(case_id)
        self._assert_split_state(ledger, case["expected_before"])
        ledger.apply(
            Split(
                event_id="SPLIT-C01",
                when=moment("2020-01-02", Phase.BEFORE_OPEN),
                evidence=evidence(case_id),
                instrument_id="SYN-A",
                ratio=case["input"]["split_ratio"],
            )
        )
        self._assert_split_state(ledger, case["expected_after"])
        self.assertFalse(ledger.state.receivables)

    def test_02_same_split_in_normalized_units_preserves_coordinates(self) -> None:
        case_id = "C02_normalized_split"
        case = CASES[case_id]
        ledger = self._split_ledger(case_id)
        self._assert_split_state(ledger, case["expected_before"])
        ledger.apply(
            Split(
                event_id="SPLIT-C02",
                when=moment("2020-01-02", Phase.BEFORE_OPEN),
                evidence=evidence(case_id),
                instrument_id="SYN-A",
                ratio=case["input"]["split_ratio"],
            )
        )
        self._assert_split_state(ledger, case["expected_after"])
        self.assertFalse(ledger.state.receivables)

    def test_03_duplicate_split_cannot_multiply_quantity_again(self) -> None:
        case = CASES["C03_duplicate_split"]
        ledger = self._split_ledger(case["input"]["reuse_case"])
        action = Split(
            event_id=case["input"]["canonical_event_id"],
            when=moment("2020-01-02", Phase.BEFORE_OPEN),
            evidence=evidence(case["id"]),
            instrument_id="SYN-A",
            ratio="2",
        )
        ledger.apply(action)
        self._assert_split_state(ledger, case["expected_after_first"])
        state, journal = ledger.state, ledger.journal
        # Retry in a later valid moment makes canonical idempotence independent
        # from the guard against time reversal.
        repeated = Split(
            event_id=case["input"]["canonical_event_id"],
            when=moment("2020-01-03", Phase.BEFORE_OPEN),
            evidence=evidence(case["id"]),
            instrument_id="SYN-A",
            ratio="2",
        )
        with self.assertRaises(DuplicateEvent):
            ledger.apply(repeated)
        self._assert_unchanged(ledger, state, journal)
        self._assert_split_state(ledger, case["expected_after_duplicate"])

    def test_04_dividend_is_claim_then_cash_then_separate_reinvestment(self) -> None:
        case_id = "C04_dividend_payment_reinvestment"
        case, claim_id = CASES[case_id], "DIVIDEND-CLAIM-C04"
        inp = case["input"]
        ledger = Ledger(
            [Instrument("SYN-A", "SYNTHETIC-A")],
            cash=inp["cash"],
            positions={"SYN-A": inp["quantity"]},
            sellable={"SYN-A": inp["sellable"]},
            marks={"SYN-A": price(inp["initial_mark"], case_id)},
            selection_universe={"SYN-A"},
            as_of=moment("2020-01-01", Phase.BEFORE_OPEN),
        )
        self._assert_nav(ledger, case["expected_initial"]["nav"])
        ledger.apply(
            DividendEntitlement(
                event_id="DIVIDEND-C04",
                when=moment("2020-01-02", Phase.BEFORE_OPEN),
                evidence=evidence(case_id),
                instrument_id="SYN-A",
                amount_per_nominal_share=inp["nominal_dividend"],
                pay_date="2020-01-06",
                claim_id=claim_id,
            )
        )
        pending_mark = case["expected_after_entitlement_before_ex_mark"]
        self.assertEqual(ledger.state.cash, expected(pending_mark["cash"]))
        self.assertEqual(ledger.state.positions["SYN-A"], expected(pending_mark["quantity"]))
        self.assertEqual(
            ledger.state.receivables[claim_id].amount,
            expected(pending_mark["claim_amount"]),
        )
        self.assertNotIn("SYN-A", ledger.state.marks)
        self._assert_nav(ledger, pending_mark["nav"], pending_mark["known_subtotal"])
        ledger.apply(
            SetMark(
                event_id="EX-MARK-C04",
                when=moment("2020-01-02", Phase.MARK),
                evidence=evidence(case_id),
                instrument_id="SYN-A",
                price=price(inp["ex_mark"], case_id),
            )
        )
        ex = case["expected_after_ex"]
        self.assertEqual(ledger.state.cash, expected(ex["cash"]))
        self.assertEqual(ledger.state.positions["SYN-A"], expected(ex["quantity"]))
        self.assertEqual(ledger.state.receivables[claim_id].amount, expected(ex["claim_amount"]))
        self._assert_nav(ledger, ex["nav"])
        state, journal = ledger.state, ledger.journal
        with self.assertRaises(InsufficientCash):
            ledger.apply(
                Trade(
                    event_id="PREMATURE-REINVEST-C04",
                    when=moment("2020-01-02", Phase.TRADE),
                    evidence=evidence(case_id),
                    instrument_id="SYN-A",
                    quantity=inp["reinvestment_quantity"],
                    price=price(inp["reinvestment_price"], case_id),
                    fee=inp["reinvestment_fee"],
                )
            )
        self._assert_unchanged(ledger, state, journal)
        with self.assertRaises(PaymentNotDue):
            ledger.apply(
                PayClaim(
                    event_id="EARLY-PAY-C04",
                    when=moment("2020-01-03", Phase.PAYMENT),
                    evidence=evidence(case_id),
                    claim_id=claim_id,
                )
            )
        self._assert_unchanged(ledger, state, journal)
        ledger.apply(
            PayClaim(
                event_id="PAY-C04",
                when=moment("2020-01-06", Phase.PAYMENT),
                evidence=evidence(case_id),
                claim_id=claim_id,
            )
        )
        paid = case["expected_after_payment"]
        self.assertEqual(ledger.state.cash, expected(paid["cash"]))
        self.assertNotIn(claim_id, ledger.state.receivables)
        self._assert_nav(ledger, paid["nav"])
        state, journal = ledger.state, ledger.journal
        # A payment at the end of the day cannot fund an earlier trade phase.
        with self.assertRaises(TimeOrderError):
            ledger.apply(
                Trade(
                    event_id="BACKDATED-REINVEST-C04",
                    when=moment("2020-01-06", Phase.TRADE),
                    evidence=evidence(case_id),
                    instrument_id="SYN-A",
                    quantity=inp["reinvestment_quantity"],
                    price=price(inp["reinvestment_price"], case_id),
                    fee=inp["reinvestment_fee"],
                )
            )
        self._assert_unchanged(ledger, state, journal)
        ledger.apply(
            Trade(
                event_id="REINVEST-C04",
                when=moment("2020-01-07", Phase.TRADE),
                evidence=evidence(case_id),
                instrument_id="SYN-A",
                quantity=inp["reinvestment_quantity"],
                price=price(inp["reinvestment_price"], case_id),
                fee=inp["reinvestment_fee"],
            )
        )
        reinvest = case["expected_after_reinvestment"]
        self.assertEqual(ledger.state.cash, expected(reinvest["cash"]))
        self.assertEqual(ledger.state.positions["SYN-A"], expected(reinvest["quantity"]))
        self.assertEqual(ledger.state.sellable["SYN-A"], expected(reinvest["sellable"]))
        self.assertNotIn(claim_id, ledger.state.receivables)
        self._assert_nav(ledger, reinvest["nav"])
        # Paying the same economic claim must never create a second income.
        state, journal = ledger.state, ledger.journal
        with self.assertRaises(DuplicateEvent):
            ledger.apply(
                PayClaim(
                    event_id="PAY-C04",
                    when=moment("2020-01-08", Phase.PAYMENT),
                    evidence=evidence(case_id),
                    claim_id=claim_id,
                )
            )
        self._assert_unchanged(ledger, state, journal)

    def test_05_external_distribution_preserves_parent_and_total_value(self) -> None:
        case_id = "C05_external_distribution"
        case = CASES[case_id]
        ledger = self._distribution_ledger(case_id, "SPIN-C05")
        out = case["expected_after"]
        state = ledger.state
        self.assertEqual(state.positions["SYN-PARENT"], expected(out["parent_quantity"]))
        self.assertEqual(state.positions["SYN-CHILD"], expected(out["child_quantity"]))
        self.assertEqual(state.sellable.get("SYN-CHILD", ZERO), expected(out["child_sellable"]))
        self.assertEqual(state.cash, expected(out["cash"]))
        self.assertFalse(state.receivables)
        self._assert_nav(ledger, out["nav"])

    def test_06_fraction_remains_unknown_until_independent_cash_confirmation(self) -> None:
        case_id, event_id = "C06_fraction_unknown_cash", "SPIN-C06"
        case = CASES[case_id]
        claim_id = "FRACTION-" + event_id
        ledger = self._distribution_ledger(case_id, event_id)
        out = case["expected_after_distribution"]
        state = ledger.state
        self.assertEqual(state.positions["SYN-PARENT"], expected(out["parent_quantity"]))
        self.assertEqual(state.positions["SYN-CHILD"], expected(out["child_quantity"]))
        self.assertEqual(state.cash, expected(out["cash"]))
        self.assertIsNone(state.receivables[claim_id].amount)
        self.assertEqual(
            state.receivables[claim_id].underlying_quantity,
            expected(out["fractional_quantity"]),
        )
        self._assert_nav(ledger, out["nav"], out["known_subtotal"])
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(UnknownClaimAmount):
            ledger.apply(
                PayClaim(
                    event_id="PREMATURE-PAY-C06",
                    when=moment("2020-01-02", Phase.PAYMENT),
                    evidence=evidence(case_id),
                    claim_id=claim_id,
                )
            )
        self._assert_unchanged(ledger, before, journal)
        ledger.apply(
            ConfirmClaim(
                event_id="CONFIRM-C06",
                when=moment("2020-01-03", Phase.BEFORE_OPEN),
                evidence=evidence(case_id),
                claim_id=claim_id,
                amount=case["input"]["synthetic_later_cash_confirmation"],
                pay_date="2020-01-06",
            )
        )
        confirmed = case["expected_after_confirmation"]
        self.assertEqual(ledger.state.cash, expected(confirmed["cash"]))
        self.assertEqual(ledger.state.receivables[claim_id].amount, expected(confirmed["claim_amount"]))
        self._assert_nav(ledger, confirmed["nav"], confirmed["known_subtotal"])
        ledger.apply(
            PayClaim(
                event_id="PAY-C06",
                when=moment("2020-01-06", Phase.PAYMENT),
                evidence=evidence(case_id),
                claim_id=claim_id,
            )
        )
        paid = case["expected_after_payment"]
        self.assertEqual(ledger.state.positions["SYN-PARENT"], expected(paid["parent_quantity"]))
        self.assertEqual(ledger.state.positions["SYN-CHILD"], expected(paid["child_quantity"]))
        self.assertEqual(ledger.state.cash, expected(paid["cash"]))
        self.assertNotIn(claim_id, ledger.state.receivables)
        self._assert_nav(ledger, paid["nav"], paid["known_subtotal"])

    def test_07_external_locked_position_is_valued_but_cannot_be_sold(self) -> None:
        case_id = "C07_external_security_locked"
        case = CASES[case_id]
        ledger = self._distribution_ledger(case["input"]["reuse_case"], "SPIN-C07")
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(UnavailableSale):
            ledger.apply(
                Trade(
                    event_id="LOCKED-SALE-C07",
                    when=moment("2020-01-02", Phase.TRADE),
                    evidence=evidence(case_id),
                    instrument_id="SYN-CHILD",
                    quantity="-" + case["input"]["attempted_sale_quantity"],
                    price=price(case["input"]["attempted_sale_price"], case_id),
                    fee=case["input"]["attempted_sale_fee"],
                )
            )
        self._assert_unchanged(ledger, before, journal)
        out = case["expected_after_rejection"]
        self.assertEqual(ledger.state.positions["SYN-PARENT"], expected(out["parent_quantity"]))
        self.assertEqual(ledger.state.positions["SYN-CHILD"], expected(out["child_quantity"]))
        self.assertEqual(ledger.state.sellable.get("SYN-CHILD", ZERO), expected(out["child_sellable"]))
        self.assertEqual(ledger.state.cash, expected(out["cash"]))
        self._assert_nav(ledger, out["nav"])

    def test_08_release_then_sale_of_external_security_charges_fee_once(self) -> None:
        case_id = "C08_permitted_sale_with_fee"
        case = CASES[case_id]
        ledger = self._distribution_ledger(case["input"]["reuse_case"], "SPIN-C08")
        ledger.apply(
            ReleaseShares(
                event_id="DELIVERY-C08",
                when=moment("2020-01-03", Phase.BEFORE_OPEN),
                evidence=evidence(case_id),
                instrument_id="SYN-CHILD",
                quantity=case["input"]["release_quantity"],
            )
        )
        released = case["expected_after_release"]
        self.assertEqual(ledger.state.sellable["SYN-CHILD"], expected(released["child_sellable"]))
        self.assertEqual(ledger.state.cash, expected(released["cash"]))
        self._assert_nav(ledger, released["nav"])
        sale = Trade(
            event_id="SALE-C08",
            when=moment("2020-01-03", Phase.TRADE),
            evidence=evidence(case_id),
            instrument_id="SYN-CHILD",
            quantity="-" + case["input"]["sale_quantity"],
            price=price(case["input"]["sale_price"], case_id),
            fee=case["input"]["sale_fee"],
        )
        ledger.apply(sale)
        out = case["expected_after_sale"]
        self.assertEqual(ledger.state.positions["SYN-PARENT"], expected(out["parent_quantity"]))
        self.assertEqual(ledger.state.positions.get("SYN-CHILD", ZERO), expected(out["child_quantity"]))
        self.assertEqual(ledger.state.sellable.get("SYN-CHILD", ZERO), expected(out["child_sellable"]))
        self.assertEqual(ledger.state.cash, expected(out["cash"]))
        self._assert_nav(ledger, out["nav"])
        # Neither the fee nor the proceeds may be posted again on replay.
        state, journal = ledger.state, ledger.journal
        with self.assertRaises(LedgerError):
            ledger.apply(sale)
        self._assert_unchanged(ledger, state, journal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
