"""Общая граница сведений и формат прикладных отчетов"""

import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r185 import feed
from r184.acceptance import app


class Inputs(unittest.TestCase):
    def test_isolation(self):
        reader = feed._doc
        seen = []

        def inspect(k):
            seen.append(k)
            return reader(k)

        with patch.object(feed, "_doc", inspect):
            plan = feed.plan("B")
            self.assertEqual(seen, ["plan"])
            self.assertNotIn("sales", plan)
            seen.clear()
            sold = feed.sold("H", "half")
            self.assertEqual(seen, ["plan", "sales"])
            self.assertNotIn("buys", sold)
            self.assertEqual(sold["sales"]["guard"]["status"], "BREACH")

    def test_replies(self):
        for m in feed.MODELS:
            for mode in feed.MODES:
                state = feed.closed(m, mode)
                current = feed.plan(m)
                for k in app.STAGES:
                    self.assertEqual(state[k]["reply"]["request"], app.digest(current))
                    current[k] = state[k]
                self.assertEqual(feed.stage(current), "close")
                result = state["close"]["result"]
                self.assertEqual(feed.snapshot(result["book"])["nav"], result["nav"])
                self.assertEqual(len(result["book"]["history"]), 73)

    def test_inputs(self):
        with self.assertRaisesRegex(ValueError, "STOP"):
            feed.sold("B", "unreported")
        s = feed.closed("B", "full")
        self.assertEqual(s["close"]["result"]["nav"], 999693544)
        self.assertEqual(feed.choice(s)["ticket"]["reserve"], 651835492)


if __name__ == "__main__":
    unittest.main()
