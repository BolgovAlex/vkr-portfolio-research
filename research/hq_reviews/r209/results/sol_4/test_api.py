"""Авторские проверки порога, совпадающих ставок и возврата знака"""

from fractions import Fraction
import unittest

from api import controls, feed


def group(price, side, quantities, caps):
    return {
        "p": price, "d": side, "qty": quantities,
        "limits": {book: price + side * cap for book, cap in caps.items()},
        "cap": min(caps.values()), "date": "TEST_DATE", "security": "TEST_ISSUE",
    }


def case(delta, groups):
    return {
        "left": "B", "right": "H", "delta": delta, "direction": (delta > 0) - (delta < 0),
        "groups": groups,
    }


class ControlsTest(unittest.TestCase):
    def test_exact_annual_thresholds_and_actual_recovery(self):
        data = feed.load()
        source = feed.case(data, "B-H", "ALL")
        annual = controls(source)
        self.assertEqual(annual["status"], "PASS")
        self.assertEqual(annual["paired_nominal"], 1502135720000)
        expected = {
            "uniform": (Fraction(140000, 993), 515134, -185076, 3579826271),
            "shared": (Fraction(160000, 2603), 143436, -1066927, 3250570425),
            "independent": (Fraction(25000, 573), 741098, -379238, 3004185103),
        }
        for name, (bp, before, at, ten) in expected.items():
            row = annual[name]
            self.assertEqual(
                (Fraction(row["threshold_bp"]), row["margin_before"], row["margin_at"], row["levels"]["10"]),
                (bp, before, at, ten),
            )
        self.assertEqual(annual["uniform"]["recoveries"], [])
        self.assertEqual(annual["coupling_at_10"]["extra_loss"], 246385322)
        self.assertEqual(annual["coupling_at_10"]["own_limit"], 0)
        threshold = Fraction(annual["independent"]["threshold_bp"])
        literal_cost = sum(
            feed.unit(g) * g["qty"]["B"] * feed.ticks(g, threshold, "B")
            for g in source["groups"].values() if "B" in g["qty"]
        )
        self.assertEqual(literal_cost, 3833482582)

        early = controls(feed.case(data, "B-M", "MODEL"))["uniform"]
        self.assertEqual([x["bp"] for x in early["losses"]], ["638000/1411", "1365000/3013"])
        self.assertEqual(early["recoveries"], [
            {"bp": "98125/217", "margin_before": -29200, "margin_at": 2941691},
        ])

    def test_touch_recovery_and_simultaneous_events(self):
        groups = {
            "first": group(10000, 1, {"B": 1}, {"B": 1}),
            "second": group(5000, 1, {"H": 1}, {"H": 1}),
        }
        uniform = controls(case(10003, groups))["uniform"]
        self.assertEqual((uniform["status"], uniform["threshold_bp"], uniform["margin_at"]), ("CROSS", "1", 0))
        self.assertEqual(uniform["recoveries"], [{"bp": "2", "margin_before": 0, "margin_at": 10003}])
        self.assertEqual(uniform["terminal_margin"], 10003)

        # Одинаковая ставка обоих шагов исключает промежуточное касание
        groups["second"] = group(10000, 1, {"H": 1}, {"H": 1})
        uniform = controls(case(10003, groups))["uniform"]
        self.assertEqual((uniform["status"], uniform["threshold_bp"], uniform["min_margin"]),
                         ("NO_CROSS", None, 10003))
        self.assertEqual(uniform["losses"], [])

    def test_own_sale_limit_and_initial_equality(self):
        groups = {"sell": group(10000, -1, {"B": 1, "H": 1, "M": 1}, {"B": 2, "H": 2, "M": 0})}
        result = controls(case(-9997, groups))
        self.assertEqual(result["uniform"]["status"], "NO_CROSS")
        self.assertEqual(result["shared"]["status"], "NO_CROSS")
        independent = result["independent"]
        self.assertEqual(
            (independent["threshold_bp"], independent["margin_at"], independent["steps_book"], independent["steps"]),
            ("1", 0, "H", {"sell": 1}),
        )
        self.assertEqual(independent["witness_cost"]["extra_cost"], {"B": 0, "H": 9997})
        self.assertEqual(result["coupling_at_10"]["own_limit"], 19994)
        self.assertEqual(controls(case(0, groups))["uniform"]["status"], "UNKNOWN")
        groups["sell"]["p"] = None
        self.assertEqual(controls(case(-9997, groups))["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
