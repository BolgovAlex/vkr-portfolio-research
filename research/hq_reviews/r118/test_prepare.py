import unittest

import prepare as p


class Checks(unittest.TestCase):
    def test_partition(self):
        self.assertEqual(p.counts(12, 7, 9), (5, 3, 2))

    def test_incomplete(self):
        for args in ((8, 9, 10), (10, 9, 8), (10, -1, 1)):
            with self.assertRaises(ValueError):
                p.counts(*args)

    def test_not_a_close(self):
        for k in ("zero", "quote", "absent", "blank"):
            self.assertEqual(
                p.gap_class({"price": k, "p_lag": "1", "last_ret": "blank"}),
                "last_no_ret",
            )

    def test_missing_before_end(self):
        self.assertEqual(
            p.gap_class({"price": "quote", "p_lag": "3", "last_ret": "numeric"}),
            "prior_break",
        )

    def test_last_session(self):
        self.assertEqual(
            p.gap_class({"price": "quote", "p_lag": "1", "last_ret": "numeric"}),
            "last_only",
        )

    def test_unknown_not_positive(self):
        with self.assertRaises(ValueError):
            p.gap_class({"price": "positive", "p_lag": "1", "last_ret": "numeric"})

    def test_launch(self):
        k = {"date": "2019-12-31", "model": "B"}
        data = [dict(k, year=s) for s in ("2019", "2020")]
        self.assertEqual(len(p.unique(data, "year date model")), 2)
        with self.assertRaises(ValueError):
            p.unique(data, "date model")

    def test_duplicate(self):
        row = {"year": "2019", "date": "2019-01-02", "issue": "3"}
        with self.assertRaises(ValueError):
            p.unique([row, row], "year date issue")
