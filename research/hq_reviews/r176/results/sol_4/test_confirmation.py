"""Авторские проверки окончательного подтверждения R176"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r175 import feed as previous_feed
from r175.results.sol_1.api import submit
from r176 import feed
from r176.results.sol_4.api import confirm, study


class TestConfirmation(unittest.TestCase):
    def setUp(self):
        self.state, _, self.order = feed.before_m(80, True, 0)
        self.size = submit(self.state, self.order)
        self.sale = previous_feed.order("M", -50, previous_feed.marks(3)["M"])

    def test_partial_confirms_spend_and_caps_next_sale(self):
        report = feed.report(self.order, 25)
        seen = ["buy_J", "buy_K", "buy_L"]
        inputs = (self.state, self.order, report, seen)
        before = deepcopy(inputs)

        after, journal = confirm(self.state, self.order, self.size, report, seen)

        self.assertEqual(inputs, before)
        self.assertEqual(journal, seen + ["buy_M"])
        self.assertEqual(after["cash"], self.state["cash"] - 2_502_500_000)
        self.assertEqual(after["fees"], self.state["fees"] + 2_500_000)
        self.assertEqual(after["qty"]["M"], 25)
        self.assertEqual(after["due"], self.state["due"])
        self.assertEqual(after["paid"], self.state["paid"])
        self.assertEqual(submit(after, self.sale), -25)
        for qty in (25, self.size - 25):
            with self.subTest(qty=qty), self.assertRaises(ValueError):
                confirm(after, self.order, self.size, feed.report(self.order, qty), journal)

    def test_zero_closes_without_spend_or_new_position(self):
        after, seen = confirm(self.state, self.order, self.size, feed.report(self.order, 0), [])
        self.assertEqual(after, self.state)
        self.assertIsNot(after["qty"], self.state["qty"])
        self.assertEqual(seen, ["buy_M"])
        self.assertEqual(submit(after, self.sale), 0)
        with self.assertRaises(ValueError):
            confirm(after, self.order, self.size, feed.report(self.order, 1), seen)

    def test_rejects_report_outside_submission_and_wrong_fields(self):
        before = deepcopy(self.state)
        seen = []
        zero = feed.report(self.order, 0)
        invalid_reports = (
            feed.report(self.order, self.size + 1),
            dict(zero, qty=-1),
            dict(zero, qty=False),
            dict(zero, id="buy_L"),
            dict(zero, name="L"),
            dict(zero, price=zero["price"] - 1),
            dict(zero, price=float(zero["price"])),
            dict(zero, fee=0),
            {key: value for key, value in zero.items() if key != "price"},
        )
        for report in invalid_reports:
            with self.subTest(report=report), self.assertRaises(ValueError):
                confirm(self.state, self.order, self.size, report, seen)

        with self.assertRaises(ValueError):
            confirm(self.state, self.order, self.size - 1, feed.report(self.order, self.size), seen)

        self.assertEqual(self.state, before)
        self.assertEqual(seen, [])

    def test_zero_submission_and_typed_buy_only(self):
        zero = feed.report(self.order, 0)
        after, seen = confirm(self.state, self.order, 0, zero, [])
        self.assertEqual((after, seen), (self.state, ["buy_M"]))
        with self.assertRaises(ValueError):
            confirm(self.state, self.order, False, zero, [])
        with self.assertRaises(ValueError):
            confirm(self.state, self.sale, 0, feed.report(self.sale, 0), [])

    def test_next_sale_cutoff_and_exact_fee_study(self):
        for qty, expected in ((49, -49), (50, -50), (51, -50)):
            with self.subTest(qty=qty):
                after, _ = confirm(self.state, self.order, self.size, feed.report(self.order, qty), [])
                self.assertEqual(submit(after, self.sale), expected)

        self.assertEqual(
            study(),
            dict(
                submitted=[79, 79, 79, 79],
                full_sale_from=[50, 50, 50, 50],
                unfilled_at_25=[25, 25, 25, 25],
                excess_fee_at_25=[5_400_000, 5_400_540, 5_405_400, 5_454_000],
            ),
        )


if __name__ == "__main__":
    unittest.main()
