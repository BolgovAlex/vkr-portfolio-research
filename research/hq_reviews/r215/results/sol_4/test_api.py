"""Авторские проверки порогов, достигающих сдвигов и денежных связок"""

from copy import deepcopy
from decimal import Decimal as D
import unittest

from api import _pair, execution, feed, study


def _curve(values):
    return {
        slip: {
            "nav": D(value), "commission_usd": D(0), "slippage_usd": D(0),
            "cost_usd": D(0), "carrying_effect_usd": D(0),
        }
        for slip, value in zip(feed.SLIPS, values)
    }


class ExecutionTest(unittest.TestCase):
    def test_strict_thresholds_and_window_change(self):
        r = study()
        self.assertEqual(set(r), {"cases", "summary", "panel"})
        self.assertEqual(r["summary"]["status"], "OK")
        self.assertEqual(set(r["cases"]), {"STRICT", "FLAT"})
        strict, flat = (r["cases"][p]["pairs"] for p in ("STRICT", "FLAT"))
        self.assertEqual(set(strict), set(feed.PAIRS))
        hm = strict["H-M"]["thresholds"]
        bm = strict["B-M"]["thresholds"]
        self.assertEqual(hm["common"]["sign"]["cap_bp"], 100)
        sign = hm["independent"]["sign"]
        self.assertEqual((sign["cap_bp"], sign["gap_bp"], sign["to"]), (5, 4, "NEGATIVE"))
        self.assertEqual(sign["witness"], {"left_slip_bp": 5, "right_slip_bp": 1})
        self.assertEqual(hm["independent"]["utility"]["cap_bp"], 10)
        self.assertEqual(bm["common"]["sign"]["status"], "NONE")
        self.assertEqual(bm["independent"]["sign"]["witness"], {"left_slip_bp": 5, "right_slip_bp": 25})
        self.assertEqual(flat["H-M"]["thresholds"]["common"]["sign"]["status"], "NONE")
        self.assertEqual(flat["H-M"]["thresholds"]["independent"]["utility"]["cap_bp"], 5)
        self.assertEqual(flat["B-M"]["thresholds"]["min_unequal_gap_vs_zero"]["sign"]["gap_bp"], 15)

        z = strict["H-M"]["levels"]["5"]
        self.assertEqual(z["independent_witnesses"], {
            "low": {"left_slip_bp": 5, "right_slip_bp": 0},
            "high": {"left_slip_bp": 0, "right_slip_bp": 5},
        })
        self.assertGreater(D(z["common_usd"]), 0)
        self.assertLess(D(z["independent_usd"]["low"]), 0)
        cost = sign["cost_change_vs_zero"]["left_minus_right"]
        self.assertEqual(D(cost["nav_change_usd"]).quantize(D("0.01")), D("-22882.13"))
        self.assertEqual(D(cost["commission_change_usd"]).quantize(D("0.01")), D("-308.23"))
        self.assertEqual(D(cost["slippage_change_usd"]).quantize(D("0.01")), D("10938.14"))
        self.assertLess(abs(D(cost["nav_change_usd"]) + D(cost["cost_change_usd"])
                            + D(cost["carrying_effect_change_usd"])), D("0.00001"))

        panel = r["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 12))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual(panel["rows"][1][1:5], ["11 276,73", "100 / 5", "нет / 10", "4 / 9"])

    def test_exact_threshold_and_tie_on_the_grid(self):
        left = _curve(("102", "100.5", "100", "99.5", "99", "98", "97"))
        right = _curve(("100", "100", "100", "99", "98", "97", "96"))
        pair = _pair(left, right, 12)
        rate_touch = pair["thresholds"]["common"]["utility"]
        sign_touch = pair["thresholds"]["common"]["sign"]
        self.assertEqual((rate_touch["cap_bp"], rate_touch["to"], D(rate_touch["year_pct"])),
                         (1, "AT", D("0.5")))
        self.assertEqual((sign_touch["cap_bp"], sign_touch["to"]), (5, "ZERO"))
        self.assertEqual(pair["levels"]["10"]["common_sign"], "POSITIVE")
        self.assertEqual(pair["thresholds"]["min_unequal_gap_vs_zero"]["sign"]["gap_bp"], 4)

    def test_missing_scenario_is_unknown_only_for_pairs_with_its_book(self):
        c = deepcopy(feed.cases()[0])
        del c["books"]["B"]["costs"]["25"]
        result = execution(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["books"]["B"]["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["B-M"]["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["H-M"]["status"], "OK")


if __name__ == "__main__":
    unittest.main()
