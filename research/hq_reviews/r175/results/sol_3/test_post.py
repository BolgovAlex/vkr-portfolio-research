"""Проверки денежных прав на учебных состояниях R175"""

from copy import deepcopy
import io
import json
from contextlib import redirect_stderr
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r175 import feed

from api import post, study
import run


def value(state, prices):
    return state["cash"] + sum(state["due"].values()) + sum(
        q * prices[name] * feed.CENT for name, q in state["qty"].items()
    )


class PostTests(unittest.TestCase):
    def test_primary_exact_amounts_and_phantom_purchase(self):
        unit = feed.UNIT
        self.assertEqual(study(), dict(
            free_before=[v * unit for v in (55_872, 31_896, 51_868, 27_892)],
            outstanding_before=[v * unit for v in (100, 24_076, 100, 24_076)],
            div_a=[100 * unit] * 4,
            div_i=[v * unit for v in (40, 40, 80, 80)],
            phantom_m=[0, 1, 0, 1],
        ))

    def test_dividend_is_accrued_before_sale_then_paid_after_sale(self):
        before = feed.initial()
        event = feed.dividends("A", 125)
        original = deepcopy(before)
        right = post(before, event)
        self.assertEqual(before, original)
        self.assertEqual(right["cash"], before["cash"])
        self.assertEqual(right["qty"], before["qty"])
        self.assertEqual(right["due"], {"div_A": 100 * feed.UNIT})
        self.assertEqual(value(right, feed.marks(1)), value(before, feed.marks(0)))

        after_sale = feed.before_buys(40, True)
        self.assertEqual(after_sale["qty"]["A"], 0)
        paid = post(after_sale, feed.pay("div_A"))
        self.assertIn("div_A", after_sale["due"])
        self.assertNotIn("div_A", paid["due"])
        self.assertEqual(paid["cash"], after_sale["cash"] + 100 * feed.UNIT)
        self.assertEqual(value(paid, feed.marks(1)), value(after_sale, feed.marks(1)))
        self.assertEqual(paid["fees"], after_sale["fees"])

    def test_sale_receipts_leave_dividend_unavailable(self):
        late = feed.before_buys(80, False)
        updated = late
        for name in "ABC":
            updated = post(updated, feed.pay("sale_" + name))
        self.assertEqual(updated, feed.before_buys(80, True))
        self.assertEqual(updated["cash"] - late["cash"], 23_976 * feed.UNIT)
        self.assertEqual(updated["due"], {"div_A": 100 * feed.UNIT})
        self.assertEqual(value(updated, feed.marks(1)), value(late, feed.marks(1)))

    def test_zero_claim_duplicate_and_unknown_payment(self):
        initial = feed.initial()
        event = feed.dividends("I", 100)
        zero = post(initial, event)
        self.assertEqual(zero["due"], {"div_I": 0})
        with self.assertRaisesRegex(ValueError, "DUPLICATE_RIGHT"):
            post(zero, event)
        paid = post(zero, feed.pay("div_I"))
        self.assertEqual(paid["cash"], initial["cash"])
        self.assertEqual(paid["due"], {})
        self.assertEqual(paid["paid"], ["div_I"])
        with self.assertRaisesRegex(ValueError, "DUPLICATE_PAYMENT"):
            post(paid, feed.pay("div_I"))
        with self.assertRaisesRegex(ValueError, "DUPLICATE_RIGHT"):
            post(paid, event)
        with self.assertRaisesRegex(ValueError, "UNKNOWN_PAYMENT"):
            post(initial, feed.pay("div_I"))

    def test_payment_amount_cannot_be_substituted(self):
        state = feed.before_buys(80, False)
        with self.assertRaisesRegex(ValueError, "EVENT"):
            post(state, dict(feed.pay("sale_A"), cents=0))
        with self.assertRaisesRegex(ValueError, "DUPLICATE_RIGHT"):
            post(state, dict(feed.dividends("A", 125), id="sale_A"))
        with self.assertRaisesRegex(ValueError, "DIVIDEND"):
            post(state, feed.dividends("I", True))

    def test_cli_failure_is_sanitized_and_does_not_overwrite(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            stderr = io.StringIO()
            with (patch.object(run, "_calculate", side_effect=ValueError(tmp + "/private")),
                  redirect_stderr(stderr)):
                self.assertEqual(run.main(tmp, out), 2)
                self.assertEqual(run.main(tmp, out), 2)
            payload = (out / "summary.json").read_text()
            self.assertEqual(json.loads(payload), {"result": {"status": "STOP", "reason": "INPUT_OR_CONTRACT"}})
            self.assertEqual(json.loads(stderr.getvalue()),
                             {"result": {"status": "STOP", "reason": "OUTPUT_DIRECTORY"}})
            self.assertNotIn(tmp, payload + stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
