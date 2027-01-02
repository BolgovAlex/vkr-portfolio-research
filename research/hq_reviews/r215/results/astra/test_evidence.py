"""Проверки сводок и искусственных таблиц кратностей без генерации повторов"""

from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r215 import feed
from r215.results.astra.api import _range, evidence, study


def _percentiles(runs):
    """Порядковые статистики искусственной таблицы с нумерацией от единицы"""
    def at(k):
        for x, count in sorted(runs):
            if k <= count:
                return D(x)
            k -= count
        raise AssertionError

    return (at(250) + 39 * at(251)) / 40, (39 * at(9750) + at(9751)) / 40


class TestEvidence(unittest.TestCase):
    def test_primary(self):
        main = study()["cases"]["STRICT"]["pairs"]
        bm = main["B-M"]
        self.assertEqual(D(bm["mean_bp"]).quantize(D("1e-10")), D("-8.3638008615"))
        joint = bm["blocks"]["6"]
        self.assertEqual((joint["low"], joint["high"]),
                         ("-26.3540367821084004", "9.5287733918268147"))
        self.assertEqual(joint["guaranteed_count"], 9000)
        self.assertEqual(joint["direct_status"], "UNKNOWN")
        self.assertEqual(joint["growth_rule"], "UNKNOWN")
        # M-E = (H-E) - (H-M), правый интервал отражается
        me = main["M-E"]["blocks"]["6"]
        self.assertEqual((me["low"], me["high"]),
                         ("-8.1347525938017622", "17.3411782437560664"))

    def test_every_window_and_length(self):
        for c in feed.cases():
            result = evidence(c)["pairs"]
            self.assertEqual(set(result), set(feed.PAIRS))
            for pair, row in result.items():
                direct = pair in feed.DIRECT
                for length in feed.BLOCKS:
                    block = row["blocks"][str(length)]
                    self.assertEqual(block["guaranteed_count"], 9500 if direct else 9000)
                    self.assertEqual(block["at_least_low_count"], 9750 if direct else 9500)
                    self.assertEqual(block["at_most_high_count"], 9750 if direct else 9500)
                    self.assertEqual(block["direct_status"], "OK" if direct else "UNKNOWN")
                    lo, hi = D(block["low"]), D(block["high"])
                    self.assertLess(lo, 0)
                    self.assertGreater(hi, 0)
                    if pair == "H-M":
                        inside = -feed.DELTA < lo and hi < feed.DELTA
                        self.assertEqual(inside, c["id"] == "STRICT")
                        self.assertEqual(block["growth_rule"], "PRACTICALLY_EQUAL" if inside
                                         else "INCONCLUSIVE")

    def test_sharp_joint_bound(self):
        # Шесть типов строк задают исчерпывающий пример с непересекающимися хвостами
        runs = [(-40, 0, 250), (0, -40, 250), (0, 0, 4500),
                (2, 2, 4500), (42, 2, 250), (2, 42, 250)]
        x = _percentiles([(x, n) for x, _, n in runs])
        y = _percentiles([(y, n) for _, y, n in runs])
        self.assertEqual(x, y)
        self.assertEqual(x, (-1, 3))
        sums = [(a + b, n) for a, b, n in runs]
        self.assertEqual(_percentiles(sums), (-40, 44))
        block = _range([(*x, 1), (*y, 1)], 10000)
        lo, hi = D(block["low"]), D(block["high"])
        self.assertEqual((lo, hi), (-2, 6))
        self.assertEqual(sum(n for z, n in sums if lo <= z <= hi), block["guaranteed_count"])
        self.assertEqual(sum(n for z, n in sums if z < lo), 500)
        self.assertEqual(sum(n for z, n in sums if z > hi), 500)

    def test_tied_percentiles(self):
        x = _percentiles([(-1, 249), (0, 9502), (1, 249)])
        self.assertEqual(x, (0, 0))
        self.assertEqual(_range([(*x, 1)], 10000)["guaranteed_count"], 9502)

    def test_missing_and_incompatible_indices(self):
        c = feed.cases()[0]
        row = c["direct"]["H-M"]["intervals"]["6"]
        row.pop("seed")
        bm = evidence(c)["pairs"]["B-M"]["blocks"]["6"]
        self.assertIsNone(bm["guaranteed_count"])
        self.assertIsNone(bm["low"])
        row["seed"] = "1730"
        with self.assertRaisesRegex(ValueError, "^STOP"):
            evidence(c)
