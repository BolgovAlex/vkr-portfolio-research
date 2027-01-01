from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r205 import feed
from r205.results.sol_3.api import _slack_counts, funding, study


def plan(buy, slack):
    return {
        "start": 200_000_000,
        "reserve": feed.reserve(buy, buy["limit"]),
        "slack": slack,
        "orders": {"TEST_A": buy},
    }


class FundingTests(unittest.TestCase):
    def test_archive_primary_and_grid_read_only_plans(self):
        reader = Path.read_text

        def plans_only(path, *args, **kwargs):
            self.assertEqual(path.name, "plans.json")
            return reader(path, *args, **kwargs)

        with patch.object(Path, "read_text", plans_only):
            report = study()
        summary = report["summary"]
        self.assertEqual(len(report["cases"]), 36)
        self.assertEqual(summary["at_primary"]["slack_doubled"], 19)
        self.assertEqual(summary["at_primary"]["zero_original_slack"], 0)
        self.assertEqual(summary["at_primary"]["blocked_buy_orders"], 0)
        self.assertEqual(
            [summary["by_book"][b]["100"]["slack_doubled"] for b in feed.BOOKS], [5, 9, 5]
        )
        best = summary["max_at_primary"]
        self.assertEqual(best["id"], "B/2019-12-31")
        self.assertEqual(best["released"], 3_214_013_915)
        self.assertEqual(best["released_fee"], 963_915)
        self.assertEqual(best["released_nominal"], 3_213_050_000)
        self.assertEqual(best["fee_share"], "3/10003")
        self.assertEqual(Fraction(best["released_bp"]), Fraction("321.4013915"))
        self.assertEqual(summary["max_on_grid"]["budget_bp"], 0)
        self.assertEqual(summary["max_on_grid"]["released"], 4_010_562_808)
        row = report["cases"][best["id"]]
        self.assertEqual(row["cash"], row["reserve"] + row["slack"])
        self.assertEqual(row["slack"], row["original_slack"] + row["released"])

    def test_first_tick_over_budget_and_sale_does_not_fund_buy(self):
        buy = {"m": 10_000, "limit": 10_200, "sent": 1}
        p = plan(buy, 5_000_000)
        p["orders"]["TEST_S"] = {"m": 50_000, "limit": 49_500, "sent": -100}
        row = funding(p, 100)
        self.assertEqual(list(row["orders"]), ["TEST_A"])
        self.assertEqual(row["cash"], 107_030_600)
        self.assertEqual(row["orders"]["TEST_A"]["bound"], 10_096)
        self.assertEqual(row["reserve"], 100_990_288)
        self.assertEqual(row["released"], 1_040_312)
        self.assertEqual(row["released_fee"], 312)
        self.assertEqual(row["slack"], 6_040_312)
        self.assertLessEqual(feed.rate(buy, 10_096), 100)
        self.assertGreater(feed.rate(buy, 10_097), 100)

    def test_block_and_zero_slack_are_separate(self):
        buy = {"m": 1, "limit": 1, "sent": 1}
        p = plan(buy, 0)
        row = funding(p, 0)
        self.assertEqual(row["status"], "BLOCK")
        self.assertEqual(row["blocked"], ["TEST_A"])
        self.assertIsNone(row["orders"]["TEST_A"]["bound"])
        self.assertEqual(row["reserve"], 0)
        self.assertEqual(row["slack"], 10_003)
        stats = _slack_counts([row])
        self.assertEqual(stats["slack_doubled"], 0)
        self.assertEqual(stats["zero_original_slack"], 1)
        self.assertEqual(stats["zero_to_positive_slack"], 1)
        exact = funding(p, 3)
        self.assertEqual(exact["status"], "PASS")
        self.assertEqual(exact["orders"]["TEST_A"]["bound"], 1)
        self.assertEqual(feed.rate(buy, 1), 3)
        self.assertEqual(exact["released"], 0)

    def test_existing_limit_missing_price_and_conflicting_reserve(self):
        p = plan({"m": 10_000, "limit": 10_030, "sent": 1}, 5_000_000)
        row = funding(p, 100)
        self.assertEqual(row["orders"]["TEST_A"]["bound"], 10_030)
        self.assertEqual(row["released"], 0)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            funding(dict(p, reserve=p["reserve"] + 1), 100)
        p["orders"]["TEST_A"]["limit"] = None
        missing = funding(p, 100)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["cash"], p["reserve"] + p["slack"])
        self.assertIsNone(missing["reserve"])


if __name__ == "__main__":
    unittest.main()
