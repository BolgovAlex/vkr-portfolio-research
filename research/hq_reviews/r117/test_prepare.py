import unittest

import prepare as p


class Projection(unittest.TestCase):
    def setUp(self):
        self.row = {
            "year": "2020",
            "signal": "2020-09-30",
            "security_id": "a",
            "ordinal": "12",
            "rows": "1",
            "status": "CONDITIONAL",
            "reason": "OK",
            "cents": "5745",
        }

    def test_only_one_clean_mark(self):
        self.assertEqual(p.conditional(self.row), 5745)
        for k, bad in (
            ("rows", "2"),
            ("ordinal", ""),
            ("ordinal", "17"),
            ("reason", "BASIS"),
            ("status", "UNKNOWN"),
            ("cents", "0"),
        ):
            self.assertIsNone(p.conditional(self.row | {k: bad}))
        self.assertIsNone(p.conditional({}))

    def test_conflict(self):
        self.assertEqual(p.check_limit(5745, 80, 6032), "MATCH")
        self.assertEqual(p.check_limit(5745, 80, 6033), "CONFLICT")
        self.assertEqual(p.check_limit(5745, -80, 5458), "MATCH")
        self.assertEqual(p.check_limit(None, 80, 6032), "UNKNOWN")
        with self.assertRaises(ValueError):
            p.check_limit(5745, 0, 6032)

    def test_signal_scope(self):
        for k, v in (("year", "2019"), ("signal", "2020-10-30"), ("security_id", "b")):
            self.assertFalse(
                p.select_signals([self.row | {k: v}], {"a": "258"}, p.FROZEN)
            )
        with self.assertRaises(ValueError):
            p.select_signals([self.row] * 2, {"a": "258"}, p.FROZEN)

    def test_collision(self):
        with self.assertRaises(ValueError):
            p.one([{"date": "2020-09-30", "issue": "258"}] * 2)

    def test_missing_is_not_zero(self):
        for v in ("UNKNOWN", ""):
            self.assertIsNone(p.number(v))
        self.assertEqual(p.number("0"), 0)

    def test_next_session(self):
        cases = {
            "r68_lots": [],
            "r68_orders": [],
            "r68_dividends": [],
            "r70_fills": [],
            "r70_positions": [],
        }
        days = [
            {"year": "2020", "model": b, "date": d}
            for b, d in [("H", "2020-02-28"), ("H", "2020-03-02"), ("B", "2020-03-01")]
        ]
        cases.update(r70_daily=days, r70_orders=[days[0] | {"issue": "41"}])
        self.assertEqual(p.needs(cases), {("41", "2020-02-28"), ("41", "2020-03-02")})

    def test_calendar_duplicate(self):
        day = {"year": "2020", "model": "H", "date": "2020-02-28"}
        with self.assertRaises(ValueError):
            p.needs(
                {
                    "r68_lots": [],
                    "r68_orders": [],
                    "r68_dividends": [],
                    "r70_daily": [day, day],
                }
            )
