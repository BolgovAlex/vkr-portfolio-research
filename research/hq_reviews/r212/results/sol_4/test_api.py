"""Авторские проверки тарифа, независимых границ и крайних сторон"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
import unittest

from api import _effective, execution, feed, study


class ExecutionTest(unittest.TestCase):
    def test_strict_at_ten_and_control_anchors(self):
        result = study()
        self.assertEqual(set(result), {"cases", "summary", "panel"})
        self.assertEqual(result["summary"]["status"], "PASS")
        self.assertEqual(len(result["cases"]), 6)
        levels = result["cases"]["STRICT/H-M"]["levels"]
        self.assertEqual(set(levels), set(map(str, feed.RATES)))
        t = levels["10"]
        self.assertEqual((t["cheaper"], t["dearer"]), ("5", "10"))
        self.assertEqual(
            [D(t[f"{side}_nav"][end]) for side in ("left", "right") for end in ("low", "high")],
            [D("338473.5939681695"), D("364870.07748892583"),
             D("329848.8303583948"), D("354990.3969708649")],
        )
        self.assertEqual((t["archive_sign"], t["band_sign"]), ("UNKNOWN", "POSITIVE"))
        self.assertEqual((D(t["archive_delta_usd"]["low"]), D(t["archive_delta_usd"]["high"])),
                         (D("-16516.8030026954"), D("35021.24713053103")))
        self.assertEqual(t["intersection_delta_usd"], t["band_delta_usd"])
        self.assertEqual([D(t["widths_usd"][s]["band"]).quantize(D("0.01")) for s in ("left", "right")],
                         [D("115.73"), D("110.36")])
        zero, base = levels["0"], levels["3"]
        self.assertEqual((zero["cheaper"], zero["dearer"], zero["buy_equal_bp"], zero["sell_equal_bp"]),
                         ("FREE", "FREE", "UNKNOWN", "UNKNOWN"))
        self.assertEqual((base["cheaper"], base["dearer"]), ("0", "0"))
        self.assertEqual(D(base["buy_equal_bp"]), 0)
        self.assertTrue(base["single_shift_matches"])
        panel = result["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 6))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual(panel["rows"][0][-2:], ["-16 516,81 до 35 021,25", "9 247,40 до 9 473,49"])

    def test_pure_buy_and_pure_sale_with_variable_scale(self):
        case = feed.cases()[0]
        t = execution(case)["levels"]["10"]
        with localcontext(prec=65):
            buy_shift, sell_shift = (D(t[key]) / feed.BP for key in ("buy_equal_bp", "sell_equal_bp"))
            fee = D("0.001")
            self.assertLess(buy_shift, D("0.0007"))
            self.assertLess(D("0.0007"), sell_shift)
            self.assertFalse(t["single_shift_matches"])

            # Из денег покупается доля y = 1, поэтому оборот покупки равен A
            buy_cost, _ = _effective(feed.G, buy_shift)
            buy_scale = 1 / (1 + buy_cost)
            self.assertLess(abs(buy_scale - 1 / (1 + fee)), D("1e-55"))
            # При полном выходе в деньги оборот продажи равен 1
            _, sell_cost = _effective(feed.G, sell_shift)
            self.assertLess(abs((1 - sell_cost) - (1 - fee)), D("1e-55"))
        x = t["per_100k_usd"]
        self.assertEqual((D(x["additive"]["buy_error_usd"]), D(x["additive"]["sell_error_usd"])),
                         (D("0.021"), D("-0.021")))
        self.assertLess(D(x["buy_equal"]["sell_error_usd"]), 0)
        self.assertGreater(D(x["sell_equal"]["buy_error_usd"]), 0)

    def test_missing_neighbor_and_disjoint_bands(self):
        case = deepcopy(feed.cases()[0])
        for side in ("left", "right"):
            for key in ("10", "25", "50", "100"):
                del case[side]["archive"][key]
        level = execution(case)["levels"]["10"]
        self.assertEqual((level["status"], level["cheaper"], level["dearer"]), ("UNKNOWN", "5", None))
        self.assertIsNone(level["left_nav"]["low"])
        self.assertIsNotNone(level["left_nav"]["high"])

        case = deepcopy(feed.cases()[0])
        case["left"]["bands"]["10"].update(nav_lo="1", nav_hi="2")
        stopped = execution(case)
        self.assertEqual(stopped["status"], "STOP")
        self.assertEqual(stopped["levels"]["10"]["reasons"], ["EMPTY_INTERSECTION"])
        self.assertEqual(stopped["levels"]["3"]["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
