import unittest

import extract
import prepare


class Tests(unittest.TestCase):
    def test_start(self):
        self.assertEqual(prepare.marks(0), (1000, 2000))
        self.assertNotEqual(prepare.marks(1), prepare.marks(0))

    def test_rounding(self):
        self.assertEqual(prepare.price(1000, 5), 1001)
        self.assertEqual(prepare.price(1000, -5), 1000)
        self.assertEqual(prepare.price(2029, -5), 2028)
        with self.assertRaises(ValueError):
            prepare.price(1000, -10000)

    def test_suffix(self):
        s = prepare.rows(prepare.OLD / "shared/test_signal.csv")
        f = prepare.rows(prepare.OLD / "shared/test_later.csv")
        a, b = prepare.lesson(s, f)
        f[42]["price_b"] = "2000"
        self.assertEqual(prepare.lesson(s, f)[0], a)
        self.assertEqual(prepare.lesson(s, f)[1][:42], b[:42])
        self.assertNotEqual(prepare.lesson(s, f)[1][42], b[42])
        for before, later in zip(a[1:], b[:-1], strict=True):
            self.assertEqual(
                (before["mark_a"], before["mark_b"]),
                (later["close_a"], later["close_b"]),
            )

    def test_lags(self):
        for lag, label in [
            (1, "1"),
            (2, "2-5"),
            (5, "2-5"),
            (6, "6-10"),
            (10, "6-10"),
            (11, ">10"),
        ]:
            stat = extract.flags(["A", "A"] + [""] * lag)
            self.assertEqual(stat["lag"], lag)
            self.assertEqual(stat["lag_bin"], label)
        stat = extract.flags(["A", "", "B", ""])
        self.assertEqual(
            (stat["interior"], stat["source_change"], stat["no_later"]), (1, 1, 0)
        )
        self.assertEqual(extract.flags(["A", "", ""])["no_later"], 1)
        with self.assertRaises(ValueError):
            extract.flags(["", "A", ""])

    def test_denominator(self):
        table = prepare.rows(prepare.HERE / "reference/monthly.csv")
        counts = prepare.rows(prepare.OLD / "acceptance/output/months.csv")[-300:]
        self.assertEqual(len(prepare.check_months(table, counts)), 300)
        table[-1]["exit_missing"] = "777"
        with self.assertRaises(ValueError):
            prepare.check_months(table, counts)
