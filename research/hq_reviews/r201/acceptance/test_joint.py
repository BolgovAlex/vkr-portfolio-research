from itertools import combinations_with_replacement
from collections import defaultdict
from pathlib import Path
import sys, unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r201.acceptance import app


class Combined(unittest.TestCase):
    def test_information(self):
        with patch.object(
            app.feed, "cases", side_effect=AssertionError("поздние данные")
        ):
            plan = app.inspect("AMZN-37800-BUY", 2000)
        self.assertEqual(plan["safe_cents"], 22408)
        self.assertNotIn("rows", plan)
        self.assertLessEqual(app.Q(plan["rate_bp"]), 10)
        self.assertGreater(app.Q(plan["next_tick_bp"]), 10)

    def test_nested_tail(self):
        large = app.inspect("AMZN-37800-BUY", 2000, True)
        small = app.inspect("AMZN-37800-BUY", 500, True)
        self.assertEqual((small["full"], large["full"]), ("PASS", "FAIL"))
        r = large["rows"][2]
        self.assertEqual((r["edge"], r["hi"], r["q10"]), (10, 1346, 1346))
        self.assertTrue(r["tail_single"] and not r["tail_possible"])
        self.assertEqual((r["joint"], r["full"]), ("UNKNOWN", "FAIL"))
        self.assertEqual(r["amount_hi_micros"], 301652788696)
        self.assertLess(r["amount_hi_micros"], large["reserve_micros"])
        self.assertEqual(large["rows"][0]["hi"], 2000)
        self.assertEqual(app.inspect("AMZN-39600-SELL", 2000)["reserve_micros"], 0)

    def test_small_grid(self):
        # Перебор независим от устройства поиска на полном наборе
        groups = defaultdict(list)
        for prices in combinations_with_replacement(range(1, 6), 7):
            groups[tuple(sum(prices[:n]) for n in (1, 3, 5, 7))].append(prices)
        for sums, options in groups.items():
            rows = [
                dict(n=n, ticks=t, width=6, tail=True)
                for n, t in zip((1, 3, 5, 7), sums)
            ]
            self.assertEqual(app.last_tick(rows), min(seq[-1] for seq in options))
            for d in (-1, 1):
                for cap in (1, 2, 4, 5):
                    c = dict(q0=0, g0=0, d=d, p0=100, cap=cap, width=6)
                    accepted = [
                        [100 + d * u for u in seq if u <= cap] for seq in options
                    ]
                    lo = min(map(len, accepted))
                    hi = max(map(len, accepted))
                    gross = list(map(sum, accepted))
                    self.assertEqual(
                        app.gross_bounds(rows, c, lo, hi), (min(gross), max(gross))
                    )


if __name__ == "__main__":
    unittest.main()
