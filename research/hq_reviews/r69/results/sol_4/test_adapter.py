"""Авторские испытания приема цен только на вымышленном источнике R67"""

from copy import deepcopy
from decimal import Decimal
from unittest import TestCase

from adapter import ROUND, _prepare, _validate, digest, load_module, process, row_locks, validate


def first_issue(verdict):
    issues = verdict.get("issues")
    if not isinstance(issues, list) or len(issues) != 1:
        raise AssertionError("Ожидалась одна причина отказа")
    return issues[0]


class PriceValidationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        control = load_module("r69_sol4_test_example", ROUND.parent / "r67/control_case.py")
        cls.example = control.Example()
        cls.inputs = {}
        cls.pins = {"cases": {}, "sessions": {}}
        cls.row_seals = {}
        for day, case in cls.example.cases.items():
            _, prices, pair = cls.example.inputs(case["signal"], day)
            cls.inputs[day] = (prices, pair)
            cls.pins["cases"][day] = pair
            cls.pins["sessions"][day] = {
                "signal": case["signal"], "pair": digest(pair), "prices": digest(prices)
            }
            cls.row_seals[day] = row_locks(prices)

    def setUp(self):
        day = "2020-01-08"
        self.prices, self.pair = deepcopy(self.inputs[day])

    def approve(self, prices, pair):
        return _validate(prices, pair, self.pins, self.row_seals)

    def apply(self, prices, pair, quantity):
        return _prepare(prices, pair, quantity, self.pins, self.row_seals)

    def target(self):
        return next(row for row in self.prices["closes"] if row["security_id"] == self.pair["security_id"])

    def other(self):
        return next(row for row in self.prices["closes"] if row["security_id"] != self.pair["security_id"])

    def test_exact_slices_and_legacy_close_on_synthetic_state(self):
        for day, (prices, pair) in self.inputs.items():
            with self.subTest(date=day):
                signal, issue = pair["signal"], pair["security_id"]
                self.assertEqual(self.approve(prices, pair), {"status": "OK"})
                before = deepcopy(prices)
                index = self.example.days.index(day)
                previous = self.example.days[index - 1]
                for model, quantity in (("C", 0), ("E", 2)):
                    reply = self.apply(prices, pair, quantity)
                    self.assertEqual(
                        (reply["status"], reply["date"], reply["security_id"], reply["quantity"], reply["applied"]),
                        ("OK", day, issue, quantity, quantity > 0),
                    )
                    expected = deepcopy(before)
                    if quantity:
                        selected = next(row for row in expected["closes"] if row["security_id"] == issue)
                        selected.update(pair["changes"]["close"])
                    payload = reply.get("data")
                    assert isinstance(payload, dict)
                    self.assertEqual(payload, expected)
                    self.assertIsNot(payload["closes"], prices["closes"])

                    cash = 10_000_000_000
                    mark = self.example.price(issue, previous)
                    account = {
                        "model": model, "date": previous, "cash_micro": cash,
                        "nav_micro": cash + quantity * mark * 10_000,
                        "stock": {issue: quantity} if quantity else {},
                        "marks_cents": {issue: mark} if quantity else {},
                        "unsettled": [], "rights": [],
                    }
                    valuation = process({
                        "op": "close", "model": model, "signal": signal, "date": day,
                        "days": self.example.days, "account": account, "orders": [], **payload,
                    })
                    self.assertEqual(valuation["status"], "OK")
                    self.assertEqual(valuation["fills"], [])
                    close_cents = int(Decimal(pair["changes"]["close"]["admissible_close_usd"]) * 100)
                    self.assertEqual(valuation["prices_cents"], {issue: close_cents} if quantity else {})
                self.assertEqual(prices, before)

    def test_other_price_and_day_flag_are_rejected_at_zero_and_positive_quantity(self):
        row = self.other()
        row["source_close_usd"] = row["admissible_close_usd"] = "500.00"
        for quantity in (0, 3):
            verdict = self.apply(self.prices, self.pair, quantity)
            self.assertEqual(verdict["status"], "STOP")
            self.assertEqual(first_issue(verdict)["reason"], "ORIGINAL_CLOSE_CONFLICT")
            self.assertIn(row["security_id"], first_issue(verdict)["key"])
            self.assertNotIn("data", verdict)
        self.prices, self.pair = deepcopy(self.inputs["2020-01-08"])
        self.prices["execution"] = [deepcopy(self.target())]
        self.assertEqual(self.approve(self.prices, self.pair)["status"], "STOP")

    def test_missing_original_value_and_other_row_are_unknown(self):
        del self.target()["source_close_usd"]
        verdict = self.approve(self.prices, self.pair)
        self.assertEqual(verdict["status"], "UNKNOWN")
        self.assertEqual(first_issue(verdict)["reason"], "ORIGINAL_CLOSE_VALUE_MISSING")
        self.prices, self.pair = deepcopy(self.inputs["2020-01-08"])
        self.prices["closes"].remove(self.other())
        verdict = self.approve(self.prices, self.pair)
        self.assertEqual(verdict["status"], "UNKNOWN")
        self.assertEqual(first_issue(verdict)["reason"], "ORIGINAL_CLOSE_ROW_MISSING")
        self.prices, self.pair = deepcopy(self.inputs["2020-01-08"])
        self.prices["closes"].remove(self.target())
        verdict = self.approve(self.prices, self.pair)
        self.assertEqual(verdict["status"], "UNKNOWN")
        self.assertTrue(first_issue(verdict)["key"].endswith(self.pair["security_id"]))

    def test_required_row_duplicates_and_reordering_stop(self):
        self.prices["closes"].append(deepcopy(self.target()))
        verdict = self.approve(self.prices, self.pair)
        self.assertEqual(verdict["status"], "STOP")
        self.assertEqual(first_issue(verdict)["reason"], "DUPLICATE_PRICE_ROW")
        self.prices["closes"].pop()
        self.prices["closes"].reverse()
        self.assertEqual(self.approve(self.prices, self.pair)["status"], "STOP")

    def test_combined_missing_and_conflicting_value_stops(self):
        self.prices["closes"].remove(self.other())
        self.target()["source_close_usd"] = "100.00"
        self.assertEqual(self.approve(self.prices, self.pair)["status"], "STOP")

    def test_only_pinned_proposal_valid_and_quantity_is_an_integer(self):
        self.pair["changes"]["close"]["admissible_close_usd"] = "100.00"
        self.assertEqual(self.apply(self.prices, self.pair, 0)["status"], "STOP")
        _, self.pair = deepcopy(self.inputs["2020-01-08"])
        for quantity in (True, -1, 0.0, "0"):
            verdict = self.apply(self.prices, self.pair, quantity)
            self.assertEqual(verdict["status"], "STOP")
            self.assertEqual(first_issue(verdict)["reason"], "INVALID_QUANTITY")

    def test_public_validation_binds_hq_manifest_without_an_override(self):
        verdict = validate(self.prices, self.pair)
        self.assertEqual(verdict["status"], "STOP")
        self.assertEqual(first_issue(verdict)["reason"], "PAIR_OUTSIDE_PINNED_SCOPE")
