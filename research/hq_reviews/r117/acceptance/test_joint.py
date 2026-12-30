import unittest
from fractions import Fraction as F

import joint as j


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = j.index(j.read("session"), "issue", "date")
        cls.lots = j.index(j.read("r68_lots"), "model", "date", "issue")
        cls.earned = j.index(
            (r for r in j.read("r68_dividends") if r["kind"] == "earned"),
            "model",
            "origin",
            "issue",
        )

    def test_conflict(self):
        day = "2020-01-02"
        lot = self.lots["B", day, "323"]
        quote = self.s["323", day] | {"main": "", "reason": "CTA_VS_PATH"}
        self.assertIsNone(j.valued(lot, quote)["main_delta"])
        self.assertIsNone(j.limit_test(3, F(95), quote))

    def test_unknown_unit(self):
        day = "2020-01-02"
        lot = self.lots["B", day, "323"]
        q = self.s["323", day] | {"after": "UNKNOWN", "first_unknown": day}
        self.assertIsNone(j.limit_test(1, F(99), q))
        self.assertIsNone(j.valued(lot, q)["cta_delta"])

    def test_outside_price(self):
        self.assertIsNone(j.limit_test(80, F("60.32"), self.s["258", "2020-09-30"]))
        self.assertTrue(j.limit_test(80, F("60.32"), self.s["258", "2020-10-01"]))

    def test_distinct_side(self):
        q = self.s["258", "2020-10-01"]
        self.assertTrue(j.limit_test(-1, F("57.91"), q))
        self.assertFalse(j.limit_test(1, F("57.90"), q))
        self.assertFalse(j.limit_test(-1, F("57.92"), q))

    def test_order_formula(self):
        self.assertEqual(j.signal_limit(80, F(5745)), 6032)
        self.assertEqual(j.signal_limit(-80, F(5745)), 5458)
        with self.assertRaises(ValueError):
            j.signal_limit(0, F(5745))

    def test_right_not_paid(self):
        d = "2020-06-12"
        e = self.earned["B", d, "249"]
        claim = j.required_right(e, self.s["249", d], 138)
        self.assertEqual(claim["implied"], F("84.18"))
        with self.assertRaises(ValueError):
            j.required_right(e, self.s["249", d], 0)

    def test_unknown_claim(self):
        d = "2020-10-08"
        e = self.earned["B", d, "3"]
        claim = j.required_right(e, self.s["3", d], 208)
        self.assertEqual((claim["observed"], claim["implied"]), (F("108.16"), None))

    def test_zero_receivable(self):
        d = "2020-02-06"
        e = self.earned["B", d, "157"]
        self.assertEqual(
            j.required_right(e, self.s["157", d], 0)["status"], "ZERO_QUANTITY"
        )

    def test_unknown_is_not_flat(self):
        q = self.s["258", "2020-09-30"]
        self.assertIsNone(j.holding.need(None, q)["needed"])
        self.assertFalse(j.holding.need(0, q)["needed"])

    def test_dedup(self):
        x = self.s["249", "2020-06-12"]
        with self.assertRaises(ValueError):
            j.index([x, x], "issue", "date")

    def test_price_shift(self):
        d = "2020-01-02"

        def shift(model):
            return j.valued(
                self.lots[model, d, "323"], self.s["323", d] | {"main": "89.84"}
            )["main_delta"]

        self.assertEqual(shift("B") - shift("M"), F("0.85"))
        self.assertEqual(shift("H"), F("0.21"))

    def test_absence_is_not_zero(self):
        for result, tag in [(None, "UNKNOWN"), (True, "WITHIN"), (False, "OUTSIDE")]:
            self.assertEqual(j.compare_status(None, result), "NO_ROW_" + tag)
        self.assertEqual(j.compare_status(0, False), "AGREE")
        self.assertEqual(j.compare_status(0, True), "DIFFER")
        self.assertEqual(j.compare_status(11, None), "UNKNOWN")
