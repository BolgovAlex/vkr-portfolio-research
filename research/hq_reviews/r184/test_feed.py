"""Общий контроль времени, бюджета и целой цены до выдачи заданий"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r184 import feed
from r105.results.sol_4.execution import prepare


class Inputs(unittest.TestCase):
    def test_isolation(self):
        reader = feed.read

        def before(p):
            self.assertEqual(p.name, "open.json")
            return reader(p)

        with patch.object(feed, "read", before):
            opening = feed.initial()
            self.assertEqual(feed.snapshot(opening)["nav"], 1000 * feed.USD)
        opening["history"][-1] = feed.closing()["next"]
        with self.assertRaisesRegex(ValueError, "STOP"):
            feed.snapshot(opening)

    def test_money(self):
        c = feed.snapshot(feed.initial())
        ex = feed.example()
        batch = prepare(c["old"], ex["target"], c["cash"], c["marks"])
        self.assertEqual(batch["reserve"], ex["ticket"]["reserve"])
        self.assertEqual(
            {k: list(v) for k, v in batch["orders"].items()},
            ex["ticket"]["sells"] | ex["ticket"]["buys"],
        )
        pay = ex["payments"]
        self.assertEqual(sum(r["net"] for r in ex["sales"].values()), pay["sales_net"])
        self.assertEqual(sum(pay["claims"].values()), pay["sales_net"] + pay["earned"])
        last = feed.closing()["next"]
        feed.check_bar(last, 73, c["marks"])
        cash = c["cash"] + ex["buys"]["TEST_C"]["net"] + pay["credited"]
        self.assertEqual(cash, 738984700)
        nav = feed.check_state(
            73, cash, dict(TEST_A=9, TEST_C=17), pay["claims"], last["marks"]
        )
        self.assertEqual(nav, 1001853736)

    def test_missing_and_invalid(self):
        b = feed.initial()
        del b["history"][1]["marks"]["TEST_B"]
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            feed.snapshot(b)
        for q in (True, 0, -1, None):
            with self.assertRaises(ValueError):
                feed.integer(q, 1)


if __name__ == "__main__":
    unittest.main()
