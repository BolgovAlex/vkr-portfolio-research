from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r206 import feed
from r206.results.sol_3.api import cash, study


def plan(start, common_bp, orders, slack=0):
    orders = {
        key: dict(o, common=feed.cap(o, abs(o["sent"]) * o["m"] * common_bp))
        for key, o in orders.items()
    }
    return {
        "start": start, "common_bp": common_bp, "budget": feed.allowance({"start": start}),
        "reserve": sum(feed.reserve(o, o["limit"]) for o in orders.values()),
        "slack": slack, "orders": orders,
    }


class CashTests(unittest.TestCase):
    def test_archive_primary_and_plans_only(self):
        reader = Path.read_text

        def plans_only(path, *args, **kwargs):
            self.assertEqual(path.name, "plans.json")
            return reader(path, *args, **kwargs)

        with patch.object(Path, "read_text", plans_only):
            result = study()
        self.assertEqual(len(result["cases"]), 36)
        summary = result["summary"]
        self.assertEqual(summary["slack_order"], {"equal": 13, "common": 23})
        gap = summary["max_slack_gap"]
        self.assertEqual((gap["id"], gap["equal_minus_common"]), ("M/2020-05-29", 111_763_519))
        eq, common = gap["equal"], gap["common"]
        self.assertEqual((eq["reserve"], common["reserve"]), (13_139_480_662, 13_251_244_181))
        self.assertEqual((eq["unused"], common["unused"]), (102_734_997, 3_047_854))
        self.assertEqual(eq["division_remainder"], 4)
        self.assertEqual((eq["share_remainder"], eq["cent_unused"], eq["old_limit_unused"]), (
            60, 2_846_967, 99_887_966,
        ))
        inflated = summary["max_overstated_slack"]
        self.assertEqual((inflated["equal"]["id"], inflated["equal"]["overstatement"]), (
            "B/2020-11-30", 65_764_514_725,
        ))
        for row in result["cases"].values():
            for rule in ("equal", "common"):
                r = row[rule]
                self.assertEqual(r["slack"] + r["reserve"], row["cash"])
                self.assertEqual(r["worst"], r["buy_risk"] + r["sell_risk"])
                self.assertLessEqual(r["worst"], row["budget"])

    def test_one_micro_short_of_the_next_cent(self):
        buy = {"sent": 3, "m": 50, "limit": 52}
        p = plan(12_183_599, 203, {"TEST_A": buy})
        r = cash(p)
        equal = r["equal"]
        self.assertEqual(r["budget"], 30_458)
        self.assertEqual(feed.risk(buy, 51), r["budget"] + 1)
        self.assertEqual(equal["worst"], 450)
        self.assertEqual(equal["fee_risk"], 450)
        self.assertEqual(equal["share_remainder"], 2)
        self.assertEqual(equal["cent_unused"], 30_006)
        self.assertEqual(equal["unused"], 30_008)

    def test_favorable_sale_offsets_neither_risk_nor_reserve(self):
        p = plan(1_000_001_200, 10_000, {
            "TEST_B": {"sent": 3, "m": 10_000, "limit": 10_017},
            "TEST_S": {"sent": -1, "m": 20_000, "limit": 20_100},
        }, 3_123_456)
        r = cash(p)
        equal = r["equal"]
        self.assertEqual(equal["division_remainder"], 1)
        self.assertEqual(equal["sell_risk"], 0)
        self.assertEqual(equal["worst"], 600_153)
        self.assertEqual(equal["price_risk"], 510_000)
        self.assertEqual(equal["buy_fee_at_limit"], 90_153)
        self.assertEqual(equal["sale_net_at_limit"], 200_939_700)
        self.assertEqual(equal["slack"], 3_123_456)
        self.assertEqual(equal["slack_if_sales_counted"], 204_063_156)
        common = r["common"]
        self.assertLess(common["allocation_gap"], 0)
        self.assertEqual(common["allocation_gap"] + common["old_limit_unused"], common["unused"])

    def test_block_and_empty_package(self):
        orders = {str(i): {"sent": 1, "m": 1, "limit": 1} for i in range(9)}
        orders["large"] = {"sent": 1000, "m": 1, "limit": 1}
        r = cash(plan(10_100_000, 10_000, orders))
        self.assertEqual(r["equal"]["blocked"], ["large"])
        self.assertEqual(r["equal"]["reserve"], 90_027)
        self.assertEqual(r["common"]["blocked"], [])
        empty = cash(plan(100_000_000, 10_000, {}, 10_000_000))
        self.assertIsNone(empty["equal"]["per_order_budget"])
        self.assertIsNone(empty["equal"]["division_remainder"])
        self.assertEqual(empty["equal"]["unused"], empty["budget"])
        self.assertEqual(empty["common"]["slack"], empty["cash"])

    def test_missing_and_conflicting_plan(self):
        p = plan(100_000_000, 10_000, {}, 10_000_000)
        unknown = cash(dict(p, budget=None))
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["cash"], 10_000_000)
        self.assertIsNone(unknown["equal"])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            cash(dict(p, reserve=1))


if __name__ == "__main__":
    unittest.main()
