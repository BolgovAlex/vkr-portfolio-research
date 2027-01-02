"""Искусственные примеры равного охвата и пограничных значений ES95"""

from fractions import Fraction as Q
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r218 import feed
from r218.results.astra.api import _at, _book, _threshold, tails


def _case(name, x, y):
    n, copies = feed.SCHEMES[name]
    return {"id": name, "sets": feed.design(name), "n": n, "copies": copies,
            "books": {k: {"loss": v} for k, v in
                      zip(("B", "M", "H", "E"), (x, y, [0] * feed.WINDOWS, [0] * feed.WINDOWS))}}


class TestTails(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("R217_DATA"), "Нужен разрешенный вход")
    def test_direct_formula(self):
        # Независимый контроль по рангам, в сообщениях только счетчики и знаки
        for c in feed.cases():
            result = tails(c)
            scores, pooled = {}, {}
            for k in feed.BOOKS:
                x = c["books"][k]["loss"]
                ranked = sorted(x, reverse=True)
                pooled[k] = 20 * sum(ranked[:12]) + 19 * ranked[12]
                scores[k] = []
                for starts in c["sets"]:
                    a, b = sorted(map(x.__getitem__, starts))[-2:]
                    scores[k].append(20 * b + a)
                self.assertEqual(result["books"][k]["gap_sign"], 1)
            for pair in feed.PAIRS:
                left, right = pair.split("-")
                signs = [feed.sign(a - b, 21) for a, b in zip(scores[left], scores[right])]
                row = result["pairs"][pair]
                self.assertEqual(row["own"], dict(negative=signs.count(-1), zero=signs.count(0),
                                                  positive=signs.count(1)))
                self.assertEqual(row["mean_sign"],
                                 feed.sign(sum(scores[left]) - sum(scores[right]), 21 * c["n"]))
                self.assertEqual(row["pooled_sign"], feed.sign(pooled[left] - pooled[right], 259))
            expected = {"EVEN": (22, 23, 11), "RUN": (118, 228, 127)}
            self.assertEqual((result["pairs"]["B-M"]["own"]["negative"],
                              result["pairs"]["H-M"]["own"]["negative"],
                              result["hmb_strict"]), expected[c["id"]])

    def test_synthetic_reversal(self):
        x = [0] * feed.WINDOWS
        x[0] = x[12] = 259 * feed.UNIT // 1000
        y = [3 * feed.UNIT // 100] * feed.WINDOWS
        for name, below, expected in (("EVEN", 33, Q(41, 1500)), ("RUN", 237, Q(23, 1050))):
            c = _case(name, x, y)
            result = tails(c)
            pair = result["pairs"]["B-M"]
            self.assertEqual(pair["own"]["negative"], below)
            self.assertEqual((pair["mean_sign"], pair["pooled_sign"]), (-1, 1))
            self.assertEqual(result["books"]["B"]["gap_sign"], 1)
            self.assertEqual(result["books"]["M"]["gap_sign"], 0)
            self.assertEqual(result["hmb_strict"], c["n"] - below)
            scores, pooled, _ = _book(x, c["sets"], c["copies"])
            self.assertEqual(Q(sum(scores), c["n"] * 21 * feed.UNIT), expected)
            self.assertEqual(Q(pooled, feed.WINDOWS * feed.UNIT), Q(4, 100))

    def test_boundary_ties(self):
        for x, expected in (([500, 200, 200] + [0] * 18, 20 * 500 + 200),
                            ([500] * 3 + [0] * 18, 21 * 500),
                            ([500] * 12 + [200] * 17 + [0] * 230, 240 * 500 + 19 * 200)):
            self.assertEqual(_at(x, _threshold(x)), expected)
            self.assertEqual(_at(x[::-1], _threshold(x[::-1])), expected)

    def test_shared_threshold_with_different_maxima(self):
        x = [1000] + [0] * (feed.WINDOWS - 1)
        for name, (_, copies) in feed.SCHEMES.items():
            scores, pooled, gap = _book(x, feed.design(name), copies)
            self.assertEqual(len(set(scores)), 2)
            self.assertEqual(sum(scores), copies * pooled)
            self.assertEqual(gap, 0)

    def test_sign_band(self):
        for value, sign in ((-101, -1), (-100, 0), (100, 0), (101, 1)):
            case = _case("EVEN", [value] * feed.WINDOWS, [0] * feed.WINDOWS)
            pair = tails(case)["pairs"]["B-M"]
            self.assertEqual((pair["mean_sign"], pair["pooled_sign"]), (sign, sign))
            self.assertEqual(pair["own"][("negative", "zero", "positive")[sign + 1]], case["n"])

    def test_inconsistent_multiplicity(self):
        case = _case("EVEN", [0] * feed.WINDOWS, [0] * feed.WINDOWS)
        case["copies"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            tails(case)
