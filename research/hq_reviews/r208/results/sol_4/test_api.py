"""Авторские проверки общего объема и денежного равенства"""

from fractions import Fraction
import unittest

from api import _comparison, _sum_days, study, trading


def asset(h, sent, q, m=100, p=None, fee=0):
    l = h + q
    return {"h": h, "l": l, "sent": sent, "q": q, "m": m, "v": m if l else None,
            "p": p, "fee": fee, "earned": 0}


def day(book, assets):
    # Вымышленные закрытия по исходной отметке, поэтому P = 0
    gap = sum(a["q"] * (a["p"] - a["m"]) for a in assets.values() if a["q"])
    fee = sum(a["fee"] for a in assets.values())
    return {
        "id": f"{book}/TEST", "date": "TEST", "signal": "TEST_SIGNAL", "phase": "MODEL",
        "assets": assets, "opening": {"nav": 1000}, "nav": 1000 - gap - fee,
        "fee": fee, "earned": 0, "price_change": -gap,
    }


def compare(left, right):
    left_total = _sum_days([trading(left)])
    right_total = _sum_days([trading(right)])
    return _comparison([(left, right)], left_total, right_total)


class TradingTest(unittest.TestCase):
    def test_main_pair_and_scenario_entry(self):
        result = study()
        self.assertEqual(len(result["cases"]), 756)
        self.assertEqual(result["summary"]["status"], "PASS")
        self.assertEqual(
            [sum(row[field] for row in result["cases"].values()) for field in ("submitted", "filled", "rejected")],
            [431, 409, 22],
        )
        comparisons = result["summary"]["pairs"]
        self.assertEqual(len(comparisons), 9)
        all_days = comparisons["B-H/ALL"]
        self.assertEqual(all_days["overlap"]["total"]["notional"], 259523360000)
        self.assertEqual(all_days["overlap"]["total"]["notional_fraction"], {
            "left": str(Fraction(259523360000, 890003990000)),
            "right": str(Fraction(259523360000, 607665700000)),
        })
        self.assertEqual((all_days["gap_delta"], all_days["fee_delta"]), (-1955870000, 83881656))
        self.assertEqual(all_days["parts"]["common"]["cost_delta"], 0)
        self.assertEqual(all_days["distinct_cost_delta"], -1871988344)
        self.assertEqual(Fraction(all_days["cost_bp"]), Fraction(-1871988344 * 10000, 1497669690000))
        self.assertEqual(all_days["nav_change_delta"], 3833103344)
        model, scenario = comparisons["B-H/MODEL"], comparisons["B-H/PLAN_CLOSE_3"]
        self.assertEqual((model["days"], scenario["days"]), (112, 140))
        self.assertEqual(scenario["opening_nav_delta"], model["closing_nav_delta"])
        self.assertEqual((scenario["opening_nav_delta"], scenario["nav_change_delta"]), (3541761767, 291341577))
        self.assertEqual(model["cost_delta"] + scenario["cost_delta"], all_days["cost_delta"])

    def test_common_prefix_different_prices_and_opposite_sides(self):
        left = day("B", {
            "COMMON": asset(0, 4, 3, p=120, fee=2),
            "OPPOSITE": asset(0, 2, 2, p=90, fee=1),
            "SOLO": asset(1, -1, -1, p=110, fee=2),
            "REJECTED": asset(0, 1, 0),
        })
        right = day("H", {
            "COMMON": asset(0, 1, 1, p=110, fee=1),
            "OPPOSITE": asset(2, -2, -2, p=110, fee=1),
        })
        left_day = trading(left)
        self.assertEqual(
            (left_day["submitted"], left_day["filled"], left_day["rejected"], left_day["partial"]),
            (4, 3, 1, 1),
        )
        self.assertEqual(left_day["sales"]["cost"], -8)
        pair = compare(left, right)
        self.assertEqual(pair["counts"], {"same_size": 0, "different_size": 1, "one_sided": 1, "opposite": 1})
        self.assertEqual(pair["overlap"]["total"]["notional_fraction"], {"left": "1/6", "right": "1/3"})
        self.assertEqual(pair["overlap"]["sales"]["notional"], 0)
        self.assertEqual([pair["parts"][part]["cost_delta"] for part in ("common", "size", "one_sided", "opposite")],
                         ["29/3", "124/3", -8, 0])
        self.assertEqual(pair["distinct_cost_delta"], "100/3")
        self.assertEqual((pair["cost_delta"], pair["nav_change_delta"]), (43, -43))

    def test_zero_denominator_and_mismatched_mark(self):
        left = day("B", {"A": asset(0, 2, 0)})
        right = day("H", {})
        pair = compare(left, right)
        self.assertEqual((pair["status"], pair["cost_delta"]), ("PASS", 0))
        self.assertIsNone(pair["cost_bp"])
        self.assertEqual(pair["rate_status"], "UNKNOWN")
        self.assertEqual(trading(left)["buys"]["rejected"], 1)

        left = day("B", {"A": asset(0, 2, 2, p=101)})
        right = day("H", {"A": asset(0, 2, 2, m=102, p=101)})
        with self.assertRaisesRegex(ValueError, "STOP DIFFERENT_MARK"):
            compare(left, right)
        left["assets"]["A"]["p"] = None
        with self.assertRaisesRegex(ValueError, "UNKNOWN MISSING_PRICE"):
            trading(left)


if __name__ == "__main__":
    unittest.main()
