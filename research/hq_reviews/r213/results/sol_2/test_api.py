import unittest
from decimal import Decimal

from api import _interval, _money_band, feed, statement


def _case(left_cash="100", right_cash="700", left_nav=("1000", "1100"), right_nav=("800", "900")):
    months, end, ready = feed.PERIODS["STRICT"]
    return {
        "id": "STRICT/H-M",
        "period": "STRICT",
        "pair": "H-M",
        "months": months,
        "ready": ready,
        "end": end,
        "left": {"book": "H", "nav3_usd": "1000", "cash3_usd": left_cash},
        "right": {"book": "M", "nav3_usd": "1000", "cash3_usd": right_cash},
        "levels": {
            str(rate): {
                "left_usd": dict(zip(("low", "high"), left_nav)),
                "right_usd": dict(zip(("low", "high"), right_nav)),
            }
            for rate in feed.RATES
        },
    }


def _values(interval):
    return tuple(Decimal(interval[key]) for key in ("low", "high"))


class StatementTest(unittest.TestCase):
    def assert_interval(self, actual, low, high):
        self.assertEqual(_values(actual), (Decimal(low), Decimal(high)))

    def test_change_in_advantage_uses_closeout_costs(self):
        result = statement(_case())
        self.assertEqual(result["status"], "OK")
        self.assertEqual(set(result["levels"]), {str(rate) for rate in feed.RATES})
        self.assertEqual(set(result["levels"]["10"]), {str(slip) for slip in feed.SLIPS})
        row = result["levels"]["10"]["0"]
        self.assert_interval(row["left"]["loss_usd"], "0.9", "0.99")
        self.assert_interval(row["right"]["loss_usd"], "0.24", "0.27")
        self.assert_interval(row["difference_usd"], "99.37", "299.25")
        self.assert_interval(row["change_usd"], "-0.75", "-0.63")

    def test_same_nav_endpoints_balance_and_commission_uses_sale(self):
        row = statement(_case())["levels"]["10"]["100"]
        for side, nav in (("left", ("1000", "1100")), ("right", ("800", "900"))):
            values = row[side]
            for label, amount in zip(("low", "high"), nav):
                with self.subTest(side=side, bound=label):
                    cash, stocks = (Decimal(values[field][label]) for field in ("cash_usd", "stocks_usd"))
                    sale, fee, due, loss, after = (
                        Decimal(values[field][label])
                        for field in ("sale_usd", "fee_usd", "due_usd", "loss_usd", "after_usd")
                    )
                    self.assertEqual(cash + stocks, Decimal(amount))
                    self.assertEqual(sale, stocks * Decimal("0.99"))
                    self.assertEqual(fee, sale * Decimal("0.001"))
                    self.assertEqual(due, sale - fee)
                    self.assertEqual(loss, stocks - due)
                    self.assertEqual(after, cash + due)
                    self.assertEqual(after + loss, Decimal(amount))

    def test_cash_only_book_pays_nothing_at_worst_grid_point(self):
        c = _case("1000", "1000", ("1000", "1000"), ("1000", "1000"))
        result = statement(c)
        row = result["levels"]["50"]["100"]
        self.assert_interval(row["left"]["after_usd"], "1000", "1000")
        for field in ("stocks_usd", "sale_usd", "fee_usd", "due_usd", "loss_usd"):
            self.assert_interval(row["left"][field], "0", "0")
        self.assert_interval(row["change_usd"], "0", "0")
        error = result["extra"]["50"]["fixed_cash3"]["after_error_usd"]["100"]
        self.assert_interval(error["difference_usd"], "0", "0")

    def test_shortcut_errors_preserve_common_nav(self):
        extra = statement(_case())["extra"]["10"]
        at_mark = extra["weight_80"]["after_error_usd"]["0"]
        self.assert_interval(at_mark["left"], "0.10", "0.11")
        self.assert_interval(at_mark["difference_usd"], "0.50", "0.56")
        fixed = extra["fixed_cash3"]["after_error_usd"]
        self.assert_interval(fixed["0"]["difference_usd"], "-0.15", "-0.07")
        self.assert_interval(fixed["100"]["difference_usd"], "-1.6485", "-0.7693")

    def test_invalid_frozen_cash_only_stops_that_shortcut(self):
        result = statement(_case(right_nav=("500", "800")))
        self.assertEqual(result["levels"]["10"]["0"]["status"], "OK")
        self.assertEqual(result["extra"]["10"]["weight_80"]["status"], "OK")
        self.assertEqual(result["extra"]["10"]["fixed_cash3"]["status"], "STOP")

    def test_missing_and_contradictory_bounds_preserve_other_levels(self):
        for band, status in ((None, "UNKNOWN"), ({"low": "10", "high": "9"}, "STOP")):
            with self.subTest(status=status):
                c = _case()
                c["levels"]["10"]["left_usd"] = band
                result = statement(c)
                row = result["levels"]["10"]["0"]
                self.assertEqual(row["status"], status)
                self.assertNotIn("difference_usd", row)
                self.assertIn("loss_usd", row["right"])
                self.assertEqual(result["levels"]["3"]["0"]["status"], "OK")

    def test_outward_rounding(self):
        interval = _interval((Decimal("-1e-13"), Decimal("1e-13")))
        self.assertEqual(interval, {"low": "-0.000000000001", "high": "0.000000000001"})
        self.assertEqual(_money_band(interval), "от -0,01 до 0,01")


if __name__ == "__main__":
    unittest.main()
