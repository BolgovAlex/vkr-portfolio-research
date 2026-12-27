"""Изолированные проверки преобразования без исходных цен"""
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_prices as p


class Prices(unittest.TestCase):
    def setUp(self):
        self.quote = dict(admissible="OK", source_rows="1",
                          source_status="conditional_nominal_vendor_close", unit="USD",
                          share_factor_from_anchor="1", cash_failure="False", basis_failure="False",
                          source_close_usd="50.02", admissible_close_usd="50.02")

    def test_rounding(self):
        for price, expected in ((3, 2), (5, 2), (7, 4), (9, 4)):
            self.assertEqual(p.transform(price, F(1, 2), 0.5)[0], expected)
        for price in (1, 299, 99999):
            self.assertEqual(p.transform(price, F(1), 1.)[:2], (price, price))

    def test_floor(self):
        for price, k in ((1, F(1, 2)), (0, F(3)), (-1, F(3)), (4, F(0))):
            with self.assertRaises(ValueError):
                p.transform(price, k, float(k))

    def test_origin(self):
        self.assertEqual(p.close_price(self.quote), 5002)
        for k, v in (("unit", "CENTS"), ("source_rows", "2"), ("basis_failure", "True"),
                     ("source_close_usd", "50.03"), ("cash_failure", "True"),
                     ("share_factor_from_anchor", "2"), ("admissible_close_usd", "50.021")):
            with self.assertRaises(ValueError):
                p.close_price(dict(self.quote, **{k: v}))

    def test_missing(self):
        self.assertIsNone(p.close_price(dict(self.quote, admissible="UNKNOWN")))
        self.assertIsNone(p.signal_price(dict(nominal_mark_admitted="0", admission="UNKNOWN")))
        with self.assertRaises(ValueError):
            p.signal_price(dict(nominal_mark_admitted="0", admission="CONDITIONAL"))

    def test_execution(self):
        key = dict(signal="2019-12-31", date="2020-01-02", security_id="SYNTHETIC.X")
        q = dict(self.quote, **key)
        raw = dict(marks=[], closes=[q], execution=[q], events=[], conditional=[])
        self.assertEqual(len(p.quote_rows(raw)), 2)
        for change in (dict(admissible="UNKNOWN"), dict(source_close_usd="9", admissible_close_usd="9")):
            with self.assertRaises(ValueError):
                p.quote_rows(dict(raw, execution=[dict(q, **change)]))
        with self.assertRaises(ValueError):
            p.quote_rows(dict(raw, closes=[q, q]))

    def test_pair(self):
        key = dict(signal="2019-12-31", date="2020-01-07", security_id="SYNTHETIC.X")
        q = dict(self.quote, **key, admissible="UNKNOWN", reason="CASH_FAILURE", cash_failure="True",
                 admissible_close_usd="")
        e = dict(**key, source_status="unresolved_cash_amount_or_payment", source_symbol="X",
                 event_type="dividends", cash_failure="True", v1_security_id="X001")
        plan = dict(**key, scope="SCENARIO_ONLY", scenario="PLAN_CLOSE_3", currency="USD",
                    authorization="NOT_GRANTED", event_sha256=p.row_id(e), close_sha256=p.row_id(q),
                    v1_security_id="X001", symbol="X", historical_share_usd="0.05",
                    nominal_close_usd="50.02", scheduled="2020-01-29")
        self.assertEqual(p.candidate(plan, q, e), 5002)
        for a, b, c in ((dict(plan, nominal_close_usd="50.01"), q, e),
                        (plan, q, dict(e, cash_failure="False")),
                        (plan, dict(q, admissible="OK"), e)):
            with self.assertRaises(ValueError):
                p.candidate(a, b, c)


if __name__ == "__main__":
    unittest.main()
