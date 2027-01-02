"""Авторские проверки общего сдвига, независимых цен и цены выхода"""

from decimal import Decimal as D, localcontext
import unittest

from api import execution, feed, study


def _case(left_nav, left_cash, right_nav, right_cash):
    return {
        "months": 270,
        "left": {"book": "L", "nav3_usd": left_nav, "cash3_usd": left_cash},
        "right": {"book": "R", "nav3_usd": right_nav, "cash3_usd": right_cash},
        "levels": {
            str(rate): {
                "left_usd": {"low": left_nav, "high": left_nav},
                "right_usd": {"low": right_nav, "high": right_nav},
            }
            for rate in feed.RATES
        },
    }


class ExecutionTest(unittest.TestCase):
    def test_strict_at_mark_and_independent_stress(self):
        result = study()
        self.assertEqual(set(result), {"cases", "summary", "panel"})
        self.assertEqual(result["summary"]["status"], "OK")
        self.assertEqual(len(result["cases"]), 6)
        levels = result["cases"]["STRICT/H-M"]["levels"]
        self.assertEqual(set(levels), set(map(str, feed.RATES)))
        for grid in levels.values():
            self.assertEqual(set(grid), set(map(str, feed.SLIPS)))

        at_mark, stress = (levels["10"][key] for key in ("0", "100"))
        self.assertEqual(at_mark["common_usd"], at_mark["independent_usd"])
        self.assertEqual(at_mark["independent_usd"], {"low": "9333.58430828", "high": "9373.54765897"})
        self.assertEqual(stress["common_usd"], {"low": "9258.45251067", "high": "9298.09417161"})
        self.assertEqual(stress["independent_usd"], {"low": "6485.88227302", "high": "12145.95943255"})
        self.assertEqual(stress["independent_bp"], {"low": "0.69094073", "high": "1.29386136"})
        self.assertEqual(stress["independent_decision"], {"sign": "POSITIVE", "utility": "BELOW"})

        thresholds = result["summary"]["thresholds"]
        sign, utility = thresholds["sign"], thresholds["utility"]
        self.assertEqual((sign["book"], utility["book"]), ("H", "M"))
        expected = {"sign": D("327.75845902"), "utility": D("1016.51166892")}
        for key, threshold in thresholds.items():
            self.assertEqual(threshold["region"], "CONDITIONAL")
            self.assertTrue(threshold["holds_through_100_bp"])
            self.assertEqual(D(threshold["threshold_bp"]).quantize(D("0.00000001")), expected[key])

        panel = result["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 6))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual(panel["rows"][0][1:4], [
            "9 333,58 до 9 373,55", "9 258,45 до 9 298,10", "6 485,88 до 12 145,96",
        ])

    def test_fee_base_on_same_capital_and_attaining_one_sided_threshold(self):
        fixture = _case("100000", "0", "95000", "95000")
        result = execution(fixture)
        fields = result["levels"]["10"]["100"]["exit_cost"]["left"]
        expected = {
            "slip_usd": D("1000"), "sale_usd": D("99000"), "fee_at_mark_usd": D("100"),
            "fee_usd": D("99"), "fee_base_change_usd": D("-1"),
            "extra_loss_usd": D("999"), "total_loss_usd": D("1099"),
        }
        for key, amount in expected.items():
            self.assertEqual(tuple(map(D, fields[key].values())), (amount, amount))
        self.assertEqual(D(fields["extra_loss_bp_of_nav"]), D("99.9"))
        self.assertEqual(D(fields["total_loss_bp_of_nav"]), D("109.9"))

        sign = result["extra"]["10"]["sign"]
        self.assertEqual(sign["book"], "L")
        with localcontext(prec=65):
            slip = D(sign["threshold_bp"]) / feed.BP
            left_after = D("100000") * (1 - slip) * D("0.999")
            self.assertLess(abs(left_after - D("95000")), D("1e-50"))

    def test_zero_stocks_and_zero_exit_price_boundary(self):
        all_cash = execution(_case("150", "150", "100", "100"))
        self.assertEqual(all_cash["levels"]["10"]["100"]["independent_usd"],
                         {"low": "50.00000000", "high": "50.00000000"})
        sign = all_cash["extra"]["10"]["sign"]
        self.assertEqual(sign["reason"], "NO_STOCKS_ON_BINDING_SIDE")
        self.assertIsNone(sign["threshold_bp"])
        self.assertTrue(sign["holds_through_100_bp"])

        boundary = execution(_case("150", "100", "100", "100"))["extra"]["10"]["sign"]
        self.assertEqual(boundary["region"], "CONDITIONAL")
        self.assertEqual(D(boundary["threshold_bp"]), D("10000"))

        tie = execution(_case("100", "100", "100", "100"))["extra"]["10"]["sign"]
        self.assertEqual(tie["status"], "UNKNOWN")
        self.assertIsNone(tie["threshold_bp"])


if __name__ == "__main__":
    unittest.main()
