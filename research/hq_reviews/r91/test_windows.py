"""Проверка границ и повторов"""

import unittest

from windows import chain, make, unique


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.days = [f"{i:02}" for i in range(14)]
        self.parts = [
            dict(i=i, kind=k, sessions=1, start=self.days[i], end=self.days[i + 1])
            for i, k in enumerate(["opening"] + ["complete"] * 11 + ["closing"])
        ]

    def test_calendar(self):
        chain(self.parts, self.days)
        self.parts[-1]["start"] = self.days[-3]
        with self.assertRaises(AssertionError):
            chain(self.parts, self.days)

    def test_duplicate(self):
        with self.assertRaises(AssertionError):
            unique([self.parts[0]] * 2, "i")

    def test_edges(self):
        with self.assertRaises(AssertionError):
            chain(self.parts[1:], self.days)
        with self.assertRaises(AssertionError):
            chain(self.parts, self.days + ["99"])

    def test_data(self):
        rows = list(make())
        self.assertEqual(len(rows), 117)
        self.assertEqual(sum(r[2] == "complete" for r in rows), 99)
        self.assertTrue(all(r[-1] == "0" for r in rows if r[2] == "closing"))
