"""Проверка нижних сумм через независимый расчет дефицитов"""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as Q
from math import ceil, prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r197 import feed
from r197.results.astra import api


def sample(x, y):
    return tuple(
        feed.Outcome(1, f"{i}-12-31", f"{i+1}-12-31", 12, {"B": Q(v), "H": Q(w)})
        for i, (v, w) in enumerate(zip(x, y, strict=True), 1996)
    )


def deficit(values, target):
    return sum((target - v for v in values if v < target), Q(0)) / len(values)


def passes(x, y, shift):
    left = [v + shift for v in x]
    return all(deficit(left, t) <= deficit(y, t) for t in set(left + y))


class ConcaveTest(unittest.TestCase):
    def test_primary_four_years_and_one(self):
        group = next(g for k, g, _, _ in feed.cases() if k == "B-H/1")
        original = deepcopy(group)
        bh = api.concave(group, "B", "H")
        hb = api.concave(group, "H", "B")
        self.assertEqual(group, original)
        self.assertEqual(len(group), 22)
        self.assertEqual(sum(g.value["B"] == g.value["H"] == feed.CAPITAL for g in group), 4)
        self.assertFalse(bh["holds"] or hb["holds"])
        self.assertEqual((bh["k"], hb["k"]), (4, 1))
        by_year = {int(g.end[:4]): g.value["H"] - g.value["B"] for g in group}
        gap = sum(by_year[i] for i in (1998, 1999, 2000, 2008)) / 4
        self.assertEqual(Q(bh["gap"]), gap)
        self.assertEqual(Q(hb["gap"]), -by_year[2008])
        self.assertEqual(ceil(100 * gap), 592058)
        self.assertEqual(ceil(100 * Q(hb["supplement"])), 216058)
        self.assertLess(prod(g.value["B"] / g.value["H"] for g in group), 1)
        w = hb["right_utility"]
        assert isinstance(w, dict)
        self.assertEqual(w["slope"], "1/23")
        self.assertLess(Q(w["delta"]) + Q(hb["mean_delta"]) / 23, 0)
        self.assertGreater(Q(w["delta"]) + Q(hb["mean_delta"]), 0)

    def test_all_thresholds_and_cent(self):
        results = api.study()["cases"]
        self.assertEqual(len(results), 36)
        for key, group, a, b in feed.cases():
            with self.subTest(case=key):
                row = results[key]
                x = [g.value[a] for g in group]
                y = [g.value[b] for g in group]
                shift = Q(row["supplement"])
                self.assertEqual(row["holds"], passes(x, y, 0))
                self.assertEqual(row["equal"], sorted(x) == sorted(y))
                self.assertTrue(passes(x, y, shift))
                if row["holds"]:
                    self.assertEqual(shift, 0)
                    self.assertIsNone(row["right_utility"])
                    continue
                cents = ceil(shift * 100)
                self.assertFalse(passes(x, y, Q(cents - 1, 100)))
                self.assertTrue(passes(x, y, Q(cents, 100)))
                w = row["right_utility"]
                cap, slope = Q(w["cap"]), Q(w["slope"])
                self.assertEqual(Q(w["delta"]), deficit(y, cap) - deficit(x, cap))
                self.assertLess(Q(w["delta"]), 0)
                self.assertEqual(deficit([v + shift for v in x], cap), deficit(y, cap))
                self.assertGreater(slope, 0)
                self.assertLess(sum(min(v, cap) + slope * v for v in x),
                                sum(min(v, cap) + slope * v for v in y))

    def test_ties_and_signed_gap(self):
        g = sample([1, 1, 7], [2, 2, 5])
        r = api.concave(g, "B", "H")
        self.assertEqual((r["k"], r["gap"], r["mean_delta"]), (1, "1", "0"))
        self.assertTrue(api.concave(g, "H", "B")["holds"])
        r = api.concave(sample([4, 2, 2], [2, 4, 2]), "B", "H")
        self.assertTrue(r["holds"] and r["equal"])
        self.assertEqual(r["k"], 1)
        r = api.concave(sample([4, 5], [1, 4]), "B", "H")
        self.assertEqual((r["k"], r["gap"], r["supplement"]), (2, "-2", "0"))

    def test_tiny_gap_and_empty_group(self):
        tiny = Q(1, 10**30)
        r = api.concave(sample([1], [1 + tiny]), "B", "H")
        self.assertFalse(r["holds"] or r["equal"])
        self.assertEqual(Q(r["supplement"]), tiny)
        self.assertEqual(api.concave((), "B", "H")["status"], "UNKNOWN")

    def test_invalid_inputs(self):
        g, h = sample([1, 2], [2, 1])
        for rows in ((h, g), (g, replace(h, start="1997-12-30")), sample([0], [1])):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.concave(rows, "B", "H")
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.concave((replace(g, value={"B": Q(1)}),), "B", "H")


if __name__ == "__main__":
    unittest.main()
