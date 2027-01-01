import unittest

from api import _floor_review, _summaries, feed, rounding

Q = feed.Q


def finish(m, z, w, e=0):
    row = feed.account(m, z, w, e)
    return dict(row, plans=feed.plans(row))


def sale_case(first=Q("0.099")):
    scale = Q("0.999825")
    return finish((1, 3), (first, Q("0.05")), (first / scale, Q("0.075") / scale), Q("0.10"))


class FloorTests(unittest.TestCase):
    def test_rounding_one_sale_breaks_other_target_below_general_caps(self):
        r = sale_case()
        p = r["plans"]["FLOOR"]
        flags, parts = _floor_review(r)
        self.assertEqual(p["q"], (1, 1))
        self.assertEqual((p["A"], p["B"]), (Q("0.999825"), Q("0.999800")))
        self.assertEqual(parts["sales_fee_added"], Q("0.000025"))
        self.assertTrue(flags["direction_only"])
        self.assertFalse(flags["issue"])
        self.assertFalse(flags["stocks"])

        at_limit = sale_case(first=Q("0.0999825"))
        flags, _ = _floor_review(at_limit)
        self.assertTrue(flags["direction"])
        self.assertTrue(flags["issue"])
        self.assertFalse(flags["direction_only"])

    def test_first_purchase_rounding_can_cause_failure_without_extra_sales(self):
        scale = Q("0.99887992")
        r = finish((0, 6), (Q("0.02"), Q("0.10")), (Q("0.08") / scale, Q(0)), Q("0.38"))
        p = r["plans"]["FLOOR"]
        flags, parts = _floor_review(r)
        self.assertEqual((p["A"], p["B"]), (scale, scale - Q("0.000020")))
        self.assertEqual(p["q"], (4, 0))
        self.assertEqual(p["first"], (0, 0))
        self.assertEqual(parts["sales_fee_added"], 0)
        self.assertEqual(parts["first_rounding_cost"], Q("0.000020"))
        self.assertTrue(flags["direction_only"])

    def test_exact_direction_touch_is_admitted(self):
        r = finish((1,), (Q("0.10"),), (Q("0.10"),))
        self.assertEqual(r["plans"]["FLOOR"]["B"], 1)
        self.assertTrue(r["plans"]["FLOOR"]["ok"])
        self.assertFalse(_floor_review(r)[0]["direction"])

    def test_coverage_and_counts_are_kept_separate(self):
        active = dict(book="H", status="FULL", clipped=True, variants=dict.fromkeys(feed.SIZES, sale_case()))
        rows = (active, {"book": "H", "status": "STOP"}, dict(active, book="B", status="PARTIAL", clipped=False))
        result, diagnostics = _summaries(rows)
        self.assertEqual(rounding(rows), result)
        self.assertEqual(result["H"]["FULL"]["V"]["rejected"], 1)
        self.assertEqual(result["B"]["PARTIAL"]["10000"]["rejected"], 1)
        self.assertEqual(result["B"]["FULL"]["V"]["n"], 0)
        self.assertEqual(diagnostics["coverage"]["H"]["STOP"], 1)
        self.assertEqual(diagnostics["clipped"]["H"]["FULL"], 1)
