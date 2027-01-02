import unittest
from decimal import Decimal

from api import curve, feed


def _case(b, m, monthly_b=".30", monthly_m=".24"):
    dates = [f"{i}-12-31" for i in range(1996, 1996 + len(b))]
    books = {}
    for name in feed.BOOKS:
        values = b if name == "B" else m
        fee = len(values) - 1
        books[name] = {
            "nav_usd": str(values[-1]),
            "fees_usd": str(fee),
            "max_drawdown": monthly_b if name == "B" else monthly_m,
            "marks": [
                {"date": mark, "nav_usd": str(nav), "fee_total_usd": str(i)}
                for i, (mark, nav) in enumerate(zip(dates, values))
            ],
        }
    return {"start": dates[0], "end": dates[-1], "open_usd": "100", "months": 12 * fee, "books": books}


class CurveTest(unittest.TestCase):
    def test_exact_five_pp_is_inclusive(self):
        # Просадки 4/15 и 13/60 дают разницу ровно 5 п.п.
        case = _case((100, 150, 110), (100, 120, 94))
        pair = curve(case)["pairs"]["B-M"]
        self.assertEqual(Decimal(pair["sparse_dd_pp"]), Decimal(5))
        self.assertEqual(Decimal(pair["monthly_dd_pp"]), Decimal(6))
        self.assertEqual(pair["sparse_dd_status"], "PASS")
        self.assertEqual(pair["monthly_dd_status"], "FAIL")
        self.assertTrue(pair["decision_changed"])
        self.assertEqual(pair["relative"]["recovery"]["status"], "UNKNOWN")

    def test_false_fail_at_sparse_marks(self):
        case = _case((100, 150, 100), (100, 120, 90), ".34", ".29")
        pair = curve(case)["pairs"]["B-M"]
        self.assertEqual(pair["sparse_dd_status"], "FAIL")
        self.assertEqual(pair["monthly_dd_status"], "PASS")
        self.assertTrue(pair["decision_changed"])

    def test_ratio_uses_its_own_peak_and_first_available_recovery(self):
        case = _case((100, 150, 140, 125, 175), (100, 120, 140, 100, 140), ".20", ".30")
        result = curve(case)
        pair = result["pairs"]["B-M"]
        b_points = result["books"]["B"]["points"]
        self.assertEqual([Decimal(mark["relative_to_m_pct"]) for mark in b_points], [100, 125, 100, 125, 125])
        self.assertEqual([Decimal(mark["fee_total_usd"]) for mark in b_points], [0, 1, 2, 3, 4])
        self.assertLess(Decimal(pair["sparse_dd_pp"]), 0)
        relative = pair["relative"]
        self.assertEqual(Decimal(relative["dd_pct"]), 20)
        self.assertEqual(relative["peak_date"], "1997-12-31")
        self.assertEqual(relative["trough_date"], "1998-12-31")
        self.assertEqual(relative["recovery"], {"status": "OK", "date": "1999-12-31"})

    def test_missing_monthly_value_preserves_the_sparse_curve(self):
        case = _case((100, 150, 110), (100, 120, 94))
        del case["books"]["B"]["max_drawdown"]
        result = curve(case)
        pair = result["pairs"]["B-M"]
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(pair["monthly_dd_status"], "UNKNOWN")
        self.assertEqual(pair["sparse_dd_status"], "PASS")
        self.assertTrue(pair["relative_points"])
        self.assertIsNone(pair["decision_changed"])

    def test_misaligned_dates_stop_dependent_curves(self):
        case = _case((100, 150, 110), (100, 120, 94))
        case["books"]["B"]["marks"][1]["date"] = "1997-12-30"
        result = curve(case)
        self.assertEqual(result["pairs"]["B-M"]["status"], "STOP")
        self.assertEqual(result["pairs"]["H-M"]["status"], "OK")
        self.assertEqual(result["books"]["B"]["relative_to_m_status"], "STOP")
        self.assertIsNone(result["books"]["B"]["points"][1]["relative_to_m_pct"])

    def test_prepared_windows_and_single_wrong_rejection(self):
        strict, flat = [curve(c) for c in feed.cases()]
        for result, final_2019, count in ((strict, "2019-06-28", 24), (flat, "2019-12-31", 26)):
            self.assertEqual(result["status"], "OK")
            self.assertEqual(result["decision_errors"], ["B-E"])
            pair = result["pairs"]["B-E"]
            self.assertEqual(Decimal(pair["sparse_dd_pp"]).quantize(Decimal(".01")), Decimal("8.50"))
            self.assertEqual(Decimal(pair["monthly_dd_pp"]).quantize(Decimal(".01")), Decimal("4.89"))
            self.assertEqual((pair["sparse_dd_status"], pair["monthly_dd_status"]), ("FAIL", "PASS"))
            for book in result["books"].values():
                dates = [mark["date"] for mark in book["points"]]
                self.assertEqual(dates[0], feed.START)
                self.assertEqual([mark for mark in dates if mark.startswith("2019")], [final_2019])
                self.assertEqual(len(dates), count)
        self.assertEqual(Decimal(strict["pairs"]["B-M"]["monthly_dd_pp"]), Decimal("11.948201640200795"))
        self.assertEqual(strict["pairs"]["B-M"]["monthly_dd_status"], "FAIL")
        self.assertEqual(strict["pairs"]["H-M"]["monthly_dd_status"], "PASS")


if __name__ == "__main__":
    unittest.main()
