"""Выдача поручений только при подтвержденном плане"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import signals
from r170.results.sol_2.app import EXAMPLE, quote


class TestHQ(unittest.TestCase):
    def test_receipt(self):
        plan = quote(EXAMPLE)
        self.assertEqual((plan["status"], plan["first"]["cash_pct"]), ("ALLOC", "0"))
        self.assertEqual(
            (plan["second_before_credit"], plan["second_after_full_credit"]),
            ("WAIT_CREDIT", "READY"),
        )
        self.assertEqual(plan["final"]["receivable_pct"], "0")

    def test_missing(self):
        out = quote({k: v for k, v in EXAMPLE.items() if k != "proposal"})
        self.assertEqual(out["status"], "UNKNOWN")
        self.assertNotIn("records", out)
        self.assertNotIn("actual", signals([dict(actual=[1], ready=True)])[0])


if __name__ == "__main__":
    unittest.main()
