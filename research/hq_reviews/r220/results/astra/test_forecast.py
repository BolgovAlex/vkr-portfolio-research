"""Проверки на открытых оценках и вымышленных прогнозах"""

import unittest
from decimal import Decimal as D
from fractions import Fraction as F

import api
from api import feed


def radius(band):
    return F(band["radius_num"], band["radius_den"])


def artificial(h, b, mid):
    return {"forecast": [
        dict(period="STRICT", months=270, active=205, group=g, weight=w,
             H_bp=str(h), B_bp=str(b), MID_bp=str(mid))
        for w in api.WEIGHTS for g in api.GROUPS
    ]}


class Forecast(unittest.TestCase):
    def test_loss_and_growth(self):
        result = api.study()
        for case, count, groups in (("STRICT", 2, [3, 3, 1]), ("FLAT", 3, [3, 3, 2])):
            c = result["cases"][case]
            pair = c["pairs"]["B-H"]
            self.assertLess(D(pair["year_pct"]), 0)
            self.assertEqual(pair["lower_loss_worse_growth"], count)
            self.assertEqual([c["weights"][w]["b_better_groups"] for w in api.WEIGHTS], groups)
            self.assertEqual(c["min_margin_weights"], ["H"])
        self.assertEqual(result["summary"]["min_margin_bp"], "0.727816308682064156")
        self.assertEqual(result["bridge"]["mid_nav_usd"], "UNKNOWN")
        self.assertTrue(result["bridge"]["periods"]["LATE"]["empty"])

    def test_intersect_three_chords(self):
        # Независимое пересечение по корням левой и правой хорд
        ref = feed.reference()
        for p in ("STRICT", "ALL"):
            low, high = F(0), F(1)
            for z in ref["forecast"]:
                if z["period"] != p or z["group"] != "NINE":
                    continue
                h, b, m = (F(D(z[k])) for k in ("H_bp", "B_bp", "MID_bp"))
                best = min(h, b)
                low = max(low, (h - best) / (2 * (h - m)))
                high = min(high, 1 - (b - best) / (2 * (b - m)))
                margin = best - max((h + 4 * m) / 5, (b + 4 * m) / 5)
                self.assertLess(abs(margin - F(z["control_margin_bp"])), F(1, 10**50))
            band = api._band(ref, p)
            self.assertEqual(radius(band), min(F(1, 2) - low, high - F(1, 2)))
            self.assertEqual(band["limiting_weights"], ["H"])

    def test_touch_and_ties(self):
        c = feed.cases()[0]
        # При доле 40% потеря на хорде совпадает с лучшей
        ref = artificial(6, 2, 1)
        self.assertEqual(radius(api._band(ref, "STRICT")), F(1, 10))
        self.assertEqual(D(api.forecast(c, ref)["min_margin_bp"]), 0)
        ref["forecast"][0]["MID_bp"] = "2"
        self.assertEqual(api._band(ref, "STRICT")["limiting_weights"], ["EQUAL"])
        self.assertTrue(api._band(ref, "STRICT")["empty"])
        ref = artificial(3, 3, 1)
        result = api.forecast(c, ref)
        self.assertEqual(result["best_single"], "TIE")
        self.assertEqual(result["min_margin_weights"], list(api.WEIGHTS))
        self.assertEqual(result["pairs"]["B-H"]["lower_loss_worse_growth"], 0)
        self.assertEqual(radius(api._band(ref, "STRICT")), F(1, 2))
        for ref in (artificial(3, 3, 3), artificial(3, 2, 2)):
            self.assertTrue(api._band(ref, "STRICT")["empty"])
        with self.assertRaises(ValueError):
            api._band(artificial(2, 2, 3), "STRICT")

    def test_better_forecast_can_pick_loser(self):
        # Все девять квантилей каждого выпуска совпадают, средний уровень равен 1/2
        y = (1, -1)
        h, b = (15, 14), (-11, -8)
        m = tuple(F(x + z, 2) for x, z in zip(h, b))
        for i in range(2):
            self.assertLess(abs(m[i] - y[i]), abs(b[i] - y[i]))
            self.assertLess(abs(b[i] - y[i]), abs(h[i] - y[i]))
        picks = [max(range(2), key=q.__getitem__) for q in (h, b, m)]
        self.assertEqual([y[i] for i in picks], [1, -1, -1])
