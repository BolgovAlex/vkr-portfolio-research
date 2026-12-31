"""Проверки на искусственных входах"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestIntegration(unittest.TestCase):
    def test_strict_interval(self):
        d = joint.feed.DELTA
        x = dict(mean=0.0, low=-d, high=d / 2)
        self.assertEqual(joint.verdict(x), "UNKNOWN")
        self.assertEqual(joint.verdict(dict(x, low=-d / 2)), "EQUIVALENT")
        self.assertEqual(joint.verdict(dict(mean=d, low=0, high=2 * d)), "UNKNOWN")

    def test_cash_need_of_both(self):
        row = {
            "g": {"H": 1, "B": 1},
            "points": {"H": {"x": (0.1,)}, "B": {"x": (0.1,)}},
        }

        def cash(r, a, credit):
            return dict(
                initial=0.4,
                required=0.1,
                proceeds=0.6,
                fraction=None if a == "B" else 0,
            )

        with (
            patch.object(joint, "liquidity", cash),
            patch.object(joint, "reprice", return_value=dict(factor=1, A=1)),
        ):
            with self.assertRaisesRegex(ValueError, "Недостаток"):
                joint.feasible(row)

    def test_new_price_decision_without_outcome(self):
        # Прогноз в пользу B на 10 б.п. при покупке 20% против нулевой покупки H
        capital = 1 / (1 + 0.2 * joint.feed.FEE)
        row = {
            "pred": {"mix": 0.001},
            "c": (0.0, 0.0, 0.0),
            "e": 0.0,
            "points": {
                "H": {"A": 1.0, "x": (0.0, 0.0, 0.0)},
                "B": {
                    "A": capital,
                    "x": (capital * 0.08, capital * 0.08, capital * 0.04),
                },
            },
        }
        self.assertEqual(joint.feed.choose(row["pred"]["mix"]), "B")
        self.assertEqual(joint.stressed_choice(row), "H")
        self.assertEqual(joint.stressed_choice(dict(row, r=None)), "H")


if __name__ == "__main__":
    unittest.main()
