"""Авторские проверки концентрации, неттинга и денежных границ"""

from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r208 import feed
from r208.results.sol_1 import api


def _asset(h=1, l=1, m=100, v=100, **fields):
    return dict(dict(h=h, l=l, m=m, v=v, sent=0, q=0, p=None, fee=0, earned=0, paid=0), **fields)


def _day(book, previous, date, start, change, price_change, assets, execution=False):
    return dict(
        book=book, phase=feed.EARLY, previous=previous, date=date, opening={"nav": start}, nav=start + change,
        price_change=price_change, fee=sum(x["fee"] for x in assets.values()), earned=sum(x["earned"] for x in assets.values()),
        assets=assets, execution_day=execution,
    )


class ConcentrationTest(unittest.TestCase):
    def test_primary_annual_result_and_late_gap(self):
        study = api.study()
        self.assertEqual(len(study["cases"]), 9)
        result = study["cases"]["B-H/ALL"]
        self.assertEqual((result["net"], result["top"], result["residual"], result["status"]),
                         (3_833_103_344, "CUSIP.713448108", 2_057_083_619, "PASS"))
        self.assertEqual(result["removed"], ["CUSIP.713448108", "CUSIP.74834L100", "CUSIP.278642103"])
        self.assertEqual((result["minimum"], result["before_minimum"], result["removed_residual"]),
                         (3, 533_693_339, -956_402_782))
        self.assertEqual((result["execution_day"]["top"], result["execution_day"]["residual"]),
                         ("2020-02-03", 3_100_948_215))
        late = study["cases"]["B-H/PLAN_CLOSE_3"]
        self.assertEqual((late["opening_gap"], late["net"], late["minimum"]),
                         (3_541_761_767, 291_341_577, 1))

    def test_dates_are_netted_before_issue_ranking(self):
        start = 1_000_000
        first = (
            _day("B", "2019-12-31", "2020-01-02", start, 6, 6,
                 {"A": _asset(v=106), "B": _asset()}),
            _day("H", "2019-12-31", "2020-01-02", start, 0, 0, {}),
        )
        second = (
            _day("B", "2020-01-02", "2020-01-03", start + 6, -1, -1,
                 {"A": _asset(m=106), "B": _asset(v=105)}),
            _day("H", "2020-01-02", "2020-01-03", start, 0, 0, {}),
        )
        result = api.concentration([first, second])
        self.assertEqual(result["by_issue"], {"A": 0, "B": 5})
        self.assertEqual((result["top"], result["residual"], result["status"]), ("B", 0, "FAIL"))

    def test_exact_zero_and_negative_ties(self):
        positive = api._rank({"B": 10, "A": 10, "C": -10})
        self.assertEqual((positive["top"], positive["status"], positive["removed"], positive["removed_residual"]),
                         ("A", "FAIL", ["A"], 0))
        negative = api._rank({"B": -10, "A": -10, "C": 10})
        self.assertEqual((negative["minimum"], negative["removed"], negative["removed_residual"]), (1, ["A"], 0))
        balanced = api._rank({"A": 10, "B": -10})
        self.assertEqual((balanced["status"], balanced["minimum"], balanced["removed"]), ("FAIL", 0, []))

    def test_sale_and_payment_without_a_closing_position(self):
        left = _day(
            "B", "2019-12-31", "2020-01-02", 2_000_000, -10_293, -10_000,
            {
                "SOLD": _asset(h=1, l=0, m=1_010_000, v=None, sent=-1, q=-1, p=1_000_000, fee=300),
                "RIGHT": _asset(h=0, l=0, m=None, v=None, earned=7, paid=999),
            },
            execution=True,
        )
        right = _day("H", "2019-12-31", "2020-01-02", 2_000_000, 0, 0, {}, execution=True)
        result = api.concentration([(left, right)])
        self.assertEqual(result["by_issue"], {"RIGHT": 7, "SOLD": -10_300})
        self.assertEqual(result["presence"]["neither"]["net"], -10_293)

    def test_missing_active_mark_stays_unknown(self):
        left = _day("B", "2019-12-31", "2020-01-02", 1_000_000, 5, 5, {"A": _asset(v=None)})
        right = _day("H", "2019-12-31", "2020-01-02", 1_000_000, 0, 0, {})
        result = api.concentration([(left, right)])
        self.assertEqual(result["nav_change"], 5)
        self.assertEqual(result["by_issue"], {"A": None})
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["minimum"])


if __name__ == "__main__":
    unittest.main()
