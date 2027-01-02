"""Проверки общего пересечения, строгих границ и контрольного отрезка"""

from decimal import Decimal as D, localcontext
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r214 import feed
from r214.results.astra.api import certificate, study


def artificial(h, b, mid):
    return {"nodes": {
        str(q): {"H_bp": str(h), "B_bp": str(b), "MID_bp": str(mid)}
        for q in feed.QUANTILES
    }}


class TestCertificate(unittest.TestCase):
    def test_strict_nine(self):
        main = study()["summary"]["intersections"]["STRICT"]["NINE"]
        area = main["interval"]
        self.assertEqual(main["decision"], "PASS")
        self.assertEqual(main["low_weights"], ["H"])
        self.assertEqual(main["high_weights"], ["B"])
        self.assertEqual(main["control_limits"], {"H": ["0.4"]})
        self.assertFalse(area["include_low"] or area["include_high"])
        self.assertEqual(area["low_exact"], "11514868978996689/45163039392838166")
        self.assertEqual(area["high_exact"], "5835739668253996/5996401478587741")
        self.assertEqual(D(area["width"]).quantize(D("1e-12")), D("0.718244738108"))
        self.assertEqual(D(main["control_margin_bp"]).quantize(D("1e-12")), D("0.727816308682"))

        # Прямые значения хорд по средним по разные стороны обоих корней
        means = [feed.losses(c) for c in feed.cases() if c["period"] == "STRICT"]

        def gap(a):
            return min(min(D(v["B"]), D(v["H"])) - feed.chord(v, a) for v in means)

        with localcontext() as ctx:
            ctx.prec = 60
            eps = D("1e-15")
            low, high = D(area["low"]), D(area["high"])
            for x in (low, high):
                self.assertLess(abs(gap(x)), D("1e-49"))
            for x in (low - eps, high + eps):
                self.assertLess(gap(x), 0)
            for x in (low + eps, high - eps):
                self.assertGreater(gap(x), 0)

    def test_all_groups_via_means(self):
        results = study()
        with localcontext() as ctx:
            ctx.prec = 60
            for c in feed.cases():
                for g, row in results["cases"][c["id"]]["groups"].items():
                    v = feed.losses(c, g)
                    best = min(D(v["B"]), D(v["H"]))
                    margin = best - max(feed.chord(v, a) for a in feed.CONTROL)
                    self.assertLess(abs(margin - D(row["control_margin_bp"])), D("1e-49"))
                    self.assertLess(abs(best - D(v["MID"]) - D(row["mid_gain_bp"])), D("1e-49"))
                    self.assertEqual(row["interval"]["empty"], c["period"] == "LATE")
            all_windows = results["summary"]["intersections"]
            for row in all_windows["LATE"].values():
                self.assertTrue(row["interval"]["empty"])
                self.assertEqual(row["empty_weights"], list(feed.WEIGHTS))
                self.assertEqual(row["decision"], "NO_GUARANTEE")
            self.assertEqual(all_windows["ALL"]["NINE"]["interval"]["high"], "1")
            self.assertFalse(all_windows["ALL"]["NINE"]["interval"]["include_high"])

    def test_equal_models_and_midpoint_ties(self):
        row = certificate(artificial(10, 10, 9))["groups"]["NINE"]
        self.assertEqual((row["interval"]["low"], row["interval"]["high"]), ("0", "1"))
        self.assertEqual(row["limiting_alpha"], ["0.4", "0.6"])
        self.assertEqual(D(row["control_margin_bp"]), D("0.8"))
        for h, b in ((10, 10), (10, 12), (12, 10)):
            tied = certificate(artificial(h, b, 10))["groups"]["NINE"]
            self.assertTrue(tied["interval"]["empty"])
            self.assertEqual(tied["mid_gain_bp"], "0")
            self.assertEqual(tied["decision"], "NO_GUARANTEE")

    def test_control_end_touches(self):
        for h, b, key, touch in ((5, 1, "low", "2/5"), (1, 5, "high", "3/5")):
            row = certificate(artificial(h, b, 0))["groups"]["NINE"]
            area = row["interval"]
            self.assertFalse(area["empty"])
            self.assertEqual(Fraction(area[key + "_exact"]), Fraction(touch))
            self.assertFalse(area["include_" + key])
            self.assertEqual(D(row["control_margin_bp"]), 0)
            self.assertEqual(row["decision"], "NO_GUARANTEE")

    def test_contradiction_in_one_level(self):
        c = artificial(10, 10, 9)
        c["nodes"]["5"]["MID_bp"] = "11"
        with self.assertRaisesRegex(ValueError, "^STOP"):
            certificate(c)
