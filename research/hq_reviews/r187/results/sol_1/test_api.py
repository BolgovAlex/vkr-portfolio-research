from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r187 import feed
from r187.results.sol_1.api import study, verdict


def fixture(callback):
    orders = {}
    for i, offset in enumerate(feed.OFFSETS):
        order_id = f"TEST-{offset}"
        orders[offset] = []
        for j, delay in enumerate(feed.DELAYS):
            lo, hi, cost = callback(i, j)
            scope = "VISIBLE_ONLY" if lo < hi else "COMPLETE"
            status = "UNKNOWN" if lo < hi else "FULL" if lo == 100 else "PARTIAL" if lo else "REJECT"
            orders[offset].append(
                {
                    "case_id": f"{order_id}-{delay}", "order_id": order_id, "delay_ms": delay,
                    "offset_bp": offset, "shares": 100, "scope": scope, "status": status,
                    "q_lo": lo, "q_hi": hi, "total_bps_signal": cost,
                }
            )
    return {"task_id": "TEST", "shares": 100, "orders": orders}


class TestVerdict(unittest.TestCase):
    def test_exact_budget_and_unknown_vs_proved_later_failure(self):
        def amounts(i, j):
            if i == 0:
                return (50, 100, Q(10)) if j == 0 else (50, 50, Q(10))
            if i == 1:
                return 50, 100, Q(10)
            return 50, 100, Q(10) + Q(1, 10**20)

        task = fixture(amounts)
        saved = deepcopy(task)
        with patch.object(feed, "tasks", side_effect=AssertionError("Файлы закрыты")):
            r = verdict(task)
        self.assertEqual(task, saved)
        self.assertEqual(r["by_offset"], {"0": "FAIL", "10": "UNKNOWN", "100": "FAIL"})
        self.assertEqual(r["blockers"]["0"]["case_id"], "TEST-0-100")
        self.assertEqual(r["blockers"]["10"]["case_id"], "TEST-10-0")
        self.assertEqual(r["fixed"], "UNKNOWN")
        self.assertEqual(r["unknown_offsets"], [10])
        self.assertTrue(r["blockers"]["100"]["price"])

    def test_adaptive_can_improve_and_full_quantity_is_separate(self):
        t = fixture(lambda i, j: (100, 100, Q(10)) if i == j else (50, 50, Q(10)))
        r = verdict(t)
        self.assertEqual((r["fixed"], r["adaptive"], r["price_only"]), ("FAIL", "PASS", "PASS"))
        self.assertEqual(r["failed_task_cause"], "quantity")
        t["orders"][0][1]["shares"] = 500
        with self.assertRaisesRegex(ValueError, "^STOP"):
            verdict(t)

    def test_published_primary_counts_and_equality_of_delay_control(self):
        r = study()
        self.assertEqual(r["fixed"]["counts"], {"PASS": 227, "FAIL": 34, "UNKNOWN": 27})
        self.assertEqual(r["fixed"]["upper"]["numerator"], 254)
        self.assertEqual(r["fixed"]["lower"]["denominator"], 288)
        self.assertEqual(r["adaptive"], r["fixed"])
        self.assertEqual(r["delay_comparison"]["best_by_delay_equals_100"], 864)
        self.assertEqual(r["price_only"]["counts"], {"PASS": 270, "FAIL": 16, "UNKNOWN": 2})
        self.assertEqual(r["fixed_to_price_only"]["FAIL"]["PASS"], 18)
        self.assertEqual(r["fixed_to_price_only"]["UNKNOWN"]["PASS"], 25)
        self.assertEqual(r["failure_reasons"]["failed_tasks"]["mixed"], 34)
