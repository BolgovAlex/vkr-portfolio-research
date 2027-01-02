"""Авторские проверки калибровки, вклада хвостов и касаний квантилей"""

from decimal import Decimal as D, localcontext
import unittest

from api import calibration, feed, study


def _case_with_ties():
    observations = (0, 2, 2, 3, 5, 7, 8, 10)
    nodes = {}
    for value, level in enumerate(feed.QUANTILES, start=1):
        hit = D(sum(y <= value for y in observations)) / len(observations)
        nodes[str(level)] = {
            **{m + "_hit": str(hit) for m in feed.MODELS},
            **{m + "_bp": "1" for m in feed.MODELS},
        }
    return {"nodes": nodes}


class CalibrationTest(unittest.TestCase):
    def test_measured_conflict_and_additive_tail_gain(self):
        r = study()
        self.assertEqual(set(r), {"cases", "summary", "panel"})
        self.assertEqual(r["summary"]["status"], "OK")
        self.assertEqual(len(r["cases"]), 9)
        c = r["cases"]["STRICT/EQUAL"]
        self.assertTrue(c["metric_conflict"])
        self.assertEqual(c["calibration_winners"], ["H"])
        self.assertEqual(c["loss_groups"]["nine"]["winners"], ["MID"])
        self.assertEqual(c["loss_groups"]["median"]["winners"], ["B"])
        self.assertEqual([D(c["models"][m]["mean_abs_hit_error_pp"]).quantize(D("0.000001")) for m in feed.MODELS],
                         [D("1.000123"), D("2.484766"), D("1.396773")])
        self.assertEqual(c["models"]["MID"]["worst"]["level"], 90)
        self.assertEqual(D(c["models"]["MID"]["intervals"]["90"]["inside"]).quantize(D("0.000001")),
                         D("0.925898"))

        with localcontext(prec=65):
            parts = {k: D(v) for k, v in c["mid_vs"]["H"]["contribution_bp"].items()}
            self.assertEqual(parts["total"].quantize(D("0.000001")), D("2.581739"))
            self.assertEqual(parts["tails"].quantize(D("0.000001")), D("1.246809"))
            self.assertLess(abs(parts["total"] - sum(parts[k] for k in ("lower", "median", "upper"))), D("1e-60"))
            self.assertLess(abs(parts["total"] - parts["tails"] - parts["outside_tails"]), D("1e-60"))
        late = r["cases"]["LATE/H"]
        self.assertTrue(late["metric_conflict"])
        self.assertEqual(late["loss_groups"]["nine"]["winners"], ["B"])
        self.assertGreater(D(late["mid_vs"]["B"]["tails_to_total_ratio"]), 1)

        panel = r["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 9))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual(panel["rows"][0], ["STRICT / EQUAL", "1,000", "2,485", "1,397", "92,590", "1,325"])

    def test_interval_ties_put_lower_boundary_outside_and_upper_inside(self):
        c = calibration(_case_with_ties())
        self.assertEqual(c["status"], "OK")
        x = c["models"]["MID"]["intervals"]["90"]
        self.assertEqual((x["lower_level"], x["upper_level"]), (5, 95))
        self.assertEqual((x["lower_included"], x["upper_included"]), (False, True))
        self.assertEqual([D(x[k]) for k in ("inside", "lower_exit", "upper_exit")],
                         [D("0.5"), D("0.375"), D("0.125")])
        self.assertEqual((D(x["coverage_error_pp"]), D(x["imbalance_pp"])), (D(-40), D(25)))
        self.assertEqual(c["loss_groups"]["nine"]["winners"], list(feed.MODELS))
        self.assertEqual(c["mid_vs"]["H"]["ratio_status"], "UNKNOWN")
        self.assertIsNone(c["mid_vs"]["H"]["tails_to_total_ratio"])

    def test_nonmonotone_hits_and_missing_hit(self):
        crossed = _case_with_ties()
        crossed["nodes"]["95"]["B_hit"] = "0.25"
        self.assertEqual(calibration(crossed), {"status": "STOP", "reason": "HIT_ORDER_B"})
        missing = _case_with_ties()
        missing["nodes"]["5"]["MID_hit"] = ""
        self.assertEqual(calibration(missing), {"status": "UNKNOWN", "reason": "MISSING_NODE_VALUE"})


if __name__ == "__main__":
    unittest.main()
