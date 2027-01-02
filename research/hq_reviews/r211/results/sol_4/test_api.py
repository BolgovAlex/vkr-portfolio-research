"""Авторские проверки денежных границ и достижимости"""

from decimal import Decimal as D, localcontext
from itertools import permutations, product
from math import prod
import unittest

from api import bounds, feed, study


def _year(label, opening, closing, qr_part, rq_part):
    x = D(closing) / D(opening)
    mean = feed.logmean(x, D(1))
    fee = D("-0.02") / mean
    q1 = D(qr_part) / mean - fee
    q2 = D(rq_part) / mean - fee
    r1, r2 = x.ln() - fee - q1, x.ln() - fee - q2
    logs = {"fee": fee, "q_first": q1, "q_second": q2, "r_second": r1, "r_first": r2}
    return {
        "year": label, "left": {"open": str(opening), "close": str(closing)},
        "right": {"open": "100000", "close": "100000"},
        "log_bp": {key: str(value * feed.BP) for key, value in logs.items()},
    }


def _small():
    return {
        "left": {"nav_usd": "400000"}, "right": {"nav_usd": "100000"},
        "years": [
            _year(1, 100000, 200000, "0.4", "0.45"),
            _year(2, 200000, 400000, "0.45", "0.4"),
            _year(3, 400000, 400000, "-0.25", "-0.20"),
        ],
    }


class BoundsTest(unittest.TestCase):
    def test_strict_and_flat_proofs(self):
        r = study()
        self.assertEqual(set(r), {"cases", "summary", "panel"})
        self.assertEqual(r["summary"]["status"], "PASS")
        self.assertEqual(len(r["cases"]), 6)
        strict, flat = (r["cases"][f"{window}/B-H"] for window in ("STRICT", "FLAT"))
        for case, floor in ((strict, "14519.56"), (flat, "4627.81")):
            self.assertEqual(case["compensation"], "POSITIVE")
            self.assertEqual(D(case["bounds"]["q_fee"]["low"]).quantize(feed.CENT), D(floor))
            self.assertLess(D(case["bounds"]["r"]["high"]), D(case["delta_usd"]))
            self.assertEqual(case["signs"]["fee"], "UNKNOWN")
            self.assertIsNone(case["witnesses"]["fee"]["positive"])
        self.assertGreater(D(flat["direct_bounds"]["r"]["high"]), 0)
        self.assertLess(D(flat["bounds"]["r"]["high"]), 0)
        for window in ("STRICT", "FLAT"):
            markowitz = r["cases"][f"{window}/H-M"]
            self.assertEqual(markowitz["selection_alone"], "NO")
            self.assertLess(D(markowitz["bounds"]["r"]["high"]), D(markowitz["delta_usd"]))
        self.assertEqual(r["cases"]["FLAT/H-M"]["signs"]["r"], "POSITIVE")
        panel = r["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 6))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual(panel["rows"][0][1:5], ["14 519,56", "55 015,89", "-143 519,71", "-103 023,37"])

    def test_enclosure_against_every_small_order(self):
        with localcontext(prec=70):
            c = _small()
            result = bounds(c)
            years = c["years"]
            factors = [feed.factors(row) for row in years]
            observed = []
            for sequence in permutations(range(len(years))):
                for modes in product(("qr", "rq"), repeat=len(years)):
                    sums = dict.fromkeys(("fee", "q", "r"), D(0))
                    for pos, index in enumerate(sequence):
                        x, z = factors[index]
                        before = prod(factors[i][0] for i in sequence[:pos])
                        after = prod(factors[i][1] for i in sequence[pos + 1:])
                        weight = feed.START * before * after * feed.logmean(x, z)
                        for key, value in feed.components(years[index], modes[index]).items():
                            sums[key] += value * weight
                    self.assertLess(abs(sum(sums.values()) - D(300000)), feed.CENT)
                    sums["q_fee"] = sums["q"] + sums["fee"]
                    observed.append(sums["q_fee"])
                    for key, actual in sums.items():
                        interval = result["bounds"][key]
                        self.assertLessEqual(D(interval["low"]) - D("1e-50"), actual)
                        self.assertGreaterEqual(D(interval["high"]) + D("1e-50"), actual)

            floor = D(result["bounds"]["q_fee"]["low"])
            self.assertLess(floor, 0)
            self.assertEqual(len(observed), 48)
            self.assertEqual(min(observed).quantize(feed.CENT), D("20000.00"))
            self.assertEqual(result["compensation"], "UNKNOWN")
            self.assertIsNone(result["witnesses"]["q_fee"]["negative"])
            self.assertIsNotNone(result["witnesses"]["q_fee"]["positive"])

    def test_rejects_unreconciled_capital(self):
        with localcontext(prec=70):
            c = _small()
            c["left"]["nav_usd"] = "400001"
            with self.assertRaisesRegex(ValueError, "STOP UNRECONCILED_CAPITAL"):
                bounds(c)


if __name__ == "__main__":
    unittest.main()
