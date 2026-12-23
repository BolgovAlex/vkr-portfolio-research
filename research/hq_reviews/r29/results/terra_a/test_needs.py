"""Искусственные проверки зависимости от цены"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import needs


class NeedTests(unittest.TestCase):
    def test_signal_mark_for_active_zero_and_inactive_exit(self):
        self.assertEqual(needs.price_need("SIGNAL", source_status="UNKNOWN", position=0, active=True)["action_status"], "REQUIRED")
        self.assertEqual(needs.price_need("SIGNAL", source_status="UNKNOWN", position=0, active=False)["action_status"], "NOT_REQUIRED")
        self.assertEqual(needs.price_need("SIGNAL", source_status="UNKNOWN", position=1, active=False)["action_status"], "REQUIRED")
        self.assertEqual(needs.price_need("SIGNAL", source_status="UNKNOWN", position=None, active=False)["action_status"], "UNKNOWN")

    def test_execution_depends_on_order_not_position(self):
        for held in (0, 1, None):
            with self.subTest(held=held):
                self.assertEqual(needs.price_need("EXECUTION", source_status="UNKNOWN", position=held, order=1)["action_status"], "REQUIRED")
                self.assertEqual(needs.price_need("EXECUTION", source_status="UNKNOWN", position=held, order=0)["action_status"], "NOT_REQUIRED")
        self.assertEqual(needs.price_need("EXECUTION", source_status="UNKNOWN", order=None)["action_status"], "UNKNOWN")

    def test_valuation_keeps_source_unknown_and_rights_separate(self):
        zero = needs.price_need("VALUATION", source_status="UNKNOWN", position=0, order=0)
        self.assertEqual((zero["source_status"], zero["action_status"], zero["rights_status"]), ("UNKNOWN", "NOT_REQUIRED", "SEPARATE"))
        self.assertEqual(needs.price_need("VALUATION", source_status="UNKNOWN", position=1, order=0)["action_status"], "REQUIRED")
        self.assertEqual(needs.price_need("VALUATION", source_status="UNKNOWN", position=None, order=0)["action_status"], "UNKNOWN")
        self.assertEqual(needs.price_need("VALUATION", source_status="UNKNOWN", position=0, order=1)["action_status"], "UNKNOWN")
        self.assertEqual(needs.price_need("VALUATION", source_status="STOP", position=0, order=0)["source_status"], "STOP")

    def test_invalid_values_preserve_key_in_stop(self):
        key = {"model": "H", "signal": "2020-05-29", "security_id": "CUSIP.TEST"}
        for kwargs in (dict(position=-1), dict(position="1.5"), dict(order=0.1), dict(active="1")):
            with self.subTest(kwargs=kwargs), self.assertRaises(needs.Stop) as caught:
                needs.price_need("VALUATION", source_status="UNKNOWN", key=key, **kwargs)
            self.assertEqual(caught.exception.key, key)


if __name__ == "__main__":
    unittest.main(verbosity=2)
