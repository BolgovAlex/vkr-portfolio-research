"""Авторские проверки глубины и строгого порога"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r186.results.sol_4.api import _events, _worst_vwap, depth, study


def visible(price, side="BUY", signal="100"):
    return {
        "case_id": "TEST",
        "scope": "VISIBLE_ONLY",
        "status": "UNKNOWN",
        "reason": "DEPTH",
        "l1_status": "PARTIAL",
        "q_lo": 2,
        "q_hi": 5,
        "shares": 5,
        "side": side,
        "signal_ns": 10_000_000_000,
        "offset_bp": 10,
        "vwap_usd": Q(price),
        "signal_mid_usd": Q(signal),
        "arrival_mid_usd": Q(100),
    }


class DepthTests(unittest.TestCase):
    def test_strict_thresholds_and_empty_quantity(self):
        row = visible("100.10")
        self.assertEqual(depth(row)["a_floor_bp"], "10")
        self.assertFalse(depth(row)["certain_a_over"])
        self.assertTrue(depth(row)["certain_t_over"])
        self.assertTrue(depth(row)["may_change_qty"])

        row["vwap_usd"] = Q(100 * 10010, 10003)
        self.assertEqual(depth(row)["t_floor_bp"], "10")
        self.assertFalse(depth(row)["certain_t_over"])

        row.update(status="REJECT", scope="COMPLETE", l1_status="REJECT",
                   q_lo=0, q_hi=0, vwap_usd=None)
        result = depth(row)
        for key in ("a_floor_bp", "t_floor_bp", "certain_a_over", "certain_t_over"):
            self.assertIsNone(result[key])
        self.assertFalse(result["may_change_qty"])

    def test_sell_limit_in_cents_and_both_rates_worsen(self):
        row = visible("99.96", side="SELL")
        anchor = {**row, "spread_usd": Q("0.024")}
        # Bid 99,988, лимит округляется вверх с 99,888012 до 99,89
        cap = _worst_vwap(row, anchor)
        self.assertEqual(cap, Q("99.918"))
        self.assertEqual(depth(row)["a_floor_bp"], "4")
        self.assertEqual(depth(row)["t_floor_bp"], "17497/2500")
        self.assertEqual(_events(row, cap)["t_over"], (False, True))

    def test_intersection_can_enter_and_leave(self):
        key = "a_le_10_t_over_10"
        for price, expected in (("100.05", False), ("100.09", True), ("100.11", False)):
            # Ровно эти VWAP получаются добавлением уровней 100,13 и 100,15
            with self.subTest(price=price):
                self.assertEqual(_events(visible(price), Q(price))[key], (expected, expected))

        self.assertEqual(_events(visible("100.09"), Q("100.10"))[key], (True, True))
        row = visible("100.02", signal="100.04")
        cap = Q("100.20")
        self.assertEqual(_events(row, cap)["t_over"], (False, True))
        self.assertEqual(_events(row, cap)[key], (False, False))

    def test_incompatible_scope_stops(self):
        row = {**visible("100.05"), "scope": "COMPLETE"}
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            depth(row)

    def test_saved_panel(self):
        summary = study()
        overall = summary["overall"]
        self.assertEqual(overall["visible_positive"], 2564)
        self.assertEqual(overall["complete_positive"], 2313)
        self.assertEqual(overall["l1_to_visible"]["PARTIAL"], {"FULL": 288, "PARTIAL": 288, "UNKNOWN": 251})
        self.assertEqual(overall["visible_deeper_price_count"], 575)
        self.assertEqual(overall["visible_deeper_price_unchanged_status_count"], 36)
        by_group = summary["by_size_delay"]
        self.assertEqual(sum(r["unknown"] for r in by_group if r["shares"] >= 2000), 247)
        for name, expected in (
            ("a_over", (15, 210)),
            ("t_over", (126, 298)),
            ("a_le_10_t_over_10", (61, 280)),
        ):
            with self.subTest(event=name):
                self.assertEqual(
                    tuple(overall["bounds"][name][edge] for edge in ("lower_count", "upper_count")),
                    expected,
                )
                for edge in ("lower_count", "upper_count"):
                    self.assertEqual(
                        sum(r["bounds"][name][edge] for r in by_group), overall["bounds"][name][edge]
                    )
        example = summary["first_level_example"]
        self.assertEqual((example["l1_status"], example["status"], example["q_lo"]), ("PARTIAL", "FULL", 100))


if __name__ == "__main__":
    unittest.main()
