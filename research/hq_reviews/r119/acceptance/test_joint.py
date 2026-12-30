import unittest
from fractions import Fraction

import joint as j


class Acceptance(unittest.TestCase):
    def test_calendar_boundary(self):
        rows = j.read("months")
        self.assertIsNone(j.training.window(rows[:68], "1977-10"))
        self.assertEqual(j.training.window(rows[:69], "1977-11")["total"], 57537)
        self.assertIsNone(j.training.window(rows[:68], "1977-11"))

    def test_cutoff(self):
        rows = j.read("months")
        expected = j.training.window(rows[:299], "1997-01")
        rows[299]["strict9"] = "UNKNOWN"
        self.assertEqual(j.training.window(rows, "1997-01"), expected)
        self.assertIsNone(j.training.window(rows, "1997-02"))

    def test_sign(self):
        self.assertEqual(j.training.interval(5, 1, Fraction(1, 4))[0], 0)
        self.assertLess(j.training.interval(5, 1, Fraction(1, 5))[0], 0)

    def test_missing_proof(self):
        def pick(rows):
            return [r for r in rows if r["years"] == "25" and r["scenario"] == "P"]

        hist = pick(j.read("incidence"))
        witness = pick(j.read("witness", "sol_1"))
        self.assertEqual(j.goals(hist, witness)[3], 6300)
        with self.assertRaises(ValueError):
            j.goals(hist, witness[1:])
        witness[0]["selected_current"] = "1"
        with self.assertRaises(ValueError):
            j.goals(hist, witness)

    def test_price_not_admission(self):
        cases = [
            r
            for r in j.read("follow")
            if r["population"] == "current"
            and r["years"] == "25"
            and r["end_price"] == "absent"
            and r["target"] == "price"
            and r["horizon"] == "12"
        ]
        x = j.rights.absence(cases)
        self.assertEqual((x["returned"], x["no"], x["censored"]), (0, 2994, 106))
        with self.assertRaises(ValueError):
            j.holding.delay(cases + [dict(cases[0], target="p9")])

    def test_terminal_status(self):
        rows = [
            r for r in j.read("gaps") if r["month"] >= "1997-01" and r["band"] == "60"
        ]
        x = j.market.split(rows)
        self.assertEqual((x["q_inside"], x["q_end"], x["residual"]), (645, 45, 3455))
        self.assertLess(x["absent"], x["residual"])
