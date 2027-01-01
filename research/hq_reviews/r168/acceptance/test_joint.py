"""Порог решения в учебном интерфейсе и контроль смешения"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import decisions, feed
from r168.results.sol_2.app import EXAMPLE, forecast


class Checks(unittest.TestCase):
    def test_equal(self):
        r = forecast(EXAMPLE)["forecasts"]
        self.assertEqual(
            (r["MIX"]["risk_percent"], r["MIX"]["decision"]), ("10", "ALERT")
        )
        partial = forecast({"B": [0, 0], "H": [0, None]})
        self.assertEqual(partial["forecasts"]["MIX"]["decision"], "UNKNOWN")

    def test_two_forecasts(self):
        laws = feed.laws([-0.05] * 2 + [0.02] * 8, [0.01] * 10)
        values, n, alerts = decisions(
            [
                {"ready": False},
                {"ready": True, "books": {"M": {"samples": laws, "y": -0.05}}},
            ]
        )
        self.assertEqual((values[0], n), (None, 1))
        self.assertEqual((alerts["MIX"]["hit"], alerts["B"]["miss"]), (1, 1))
        self.assertEqual(alerts["B"]["loss"], 9)


if __name__ == "__main__":
    unittest.main()
