import unittest
from fractions import Fraction as F

import joint as j


class Joint(unittest.TestCase):
    def test_window(self):
        self.assertFalse(j.window(60))
        self.assertEqual(list(j.window(61)), list(range(60)))
        self.assertEqual(list(j.window(599)), list(range(538, 598)))

    def test_multiplicity(self):
        self.assertEqual(j.cover({60: 1, 12: 7, 1: 1}, 80), (6, 120))
        self.assertEqual(j.cover({60: 1, 12: 5}, 50), (1, 60))
        self.assertEqual(j.cover({60: 0}, 80), (0, 0))

    def test_unknown_history(self):
        self.assertIsNone(j.price_cap({}, {"high": None}))
        self.assertEqual(
            j.price_cap({}, {"high": 9, "missing": 10, "p60_no_positive": None}), 9
        )

    def test_earlier_break_not_price(self):
        row = {"prior_break": "3", "last_no_ret": "1"}
        self.assertEqual(
            j.price_cap(row, {"high": 5, "missing": 7, "p60_no_positive": 4}), 1
        )

    def test_signal_distinct_from_close(self):
        self.assertFalse(j.flips(1, F(100), F(101), 100))
        self.assertTrue(j.flips(-1, F(100), F(101), 100))
        self.assertFalse(j.flips(-1, F(100), F(99), 100))
        self.assertTrue(j.flips(1, F(100), F(99), 100))

    def test_no_session_not_zero(self):
        with self.assertRaisesRegex(ValueError, "нет даты книги"):
            j.unknown_cases({}, {})

    def test_year_reset(self):
        books = j.index(j.read("books"), "year", "date", "model")
        self.assertNotEqual(
            books["2019", "2019-12-31", "H"]["position_count"],
            books["2020", "2019-12-31", "H"]["position_count"],
        )
        positions = j.index(j.read("positions"), "year", "date", "issue")
        positions["2019", "2019-01-02", "24"]["pre_H"] = "1"
        with self.assertRaises(ValueError):
            j.verify_books(books, positions, j.index(j.read("marks"), "issue", "date"))

    def test_no_undocumented_receivable(self):
        books = j.index(j.read("books"), "year", "date", "model")
        books["2020", "2020-10-08", "M"]["dividend_receivables_usd"] = "0"
        with self.assertRaisesRegex(ValueError, "остатки требований"):
            j.events(books, j.index(j.read("positions"), "year", "date", "issue"))
