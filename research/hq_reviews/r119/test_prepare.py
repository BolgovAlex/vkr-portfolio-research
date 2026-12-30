import unittest

import prepare as p


class Projection(unittest.TestCase):
    def test_follow(self):
        for h in (1, 3, 12):
            self.assertEqual(p.observation([56, 56 + h], 56, h, 599), str(h))
            self.assertEqual(p.observation([56, 57 + h], 56, h, 599), "NO")
        self.assertEqual(p.observation([], 588, 12, 599), "CENSORED")
        self.assertEqual(p.observation([599], 598, 12, 599), "1")
        self.assertEqual(p.observation([], 587, 12, 599), "NO")
        self.assertEqual(p.observation([], 587, 12, 598), "CENSORED")

    def test_last_signal(self):
        self.assertEqual(p.membership(599, 25, "60"), (0, 0, 1, 1, 0))
        self.assertEqual(p.membership(598, 25, "9"), (0, 0, 0, 0, 0))
        self.assertEqual(p.membership(597, 25, "60"), (1, 1, 1, 1, 1))
        self.assertEqual(p.membership(60, 50, "60"), (1, 52, 1, 0, 1))
        self.assertEqual(p.membership(239, 25, "60"), (1, 1, 0, 0, 0))

    def test_calendar(self):
        for years in (25, 35, 40, 50):
            for t in range(600):
                self.assertEqual(
                    p.bounds(t, years),
                    sum(
                        j - 61 <= t <= j - 2
                        for j in range(max(600 - 12 * years, 70), 600)
                    ),
                )

    def test_first_break(self):
        gaps = [(300, 1, "60", "absent", 0)]
        cal = {"price": {1: [301]}, "p9": {1: [308]}, "p60": {1: [360]}}
        with self.assertRaisesRegex(ValueError, "early admission"):
            p.aggregate(gaps, cal)
        cal["p9"] = {1: [309]}
        _, ret = p.aggregate(gaps, cal)
        self.assertEqual(ret[25, "current", "absent", 0, "p60", 60, "60"], 1)
        self.assertEqual(ret[25, "train", "absent", 0, "p9", 12, "9"], 1)

    def test_same_issue(self):
        gaps = [
            (300, 1, "60", "quote", 1),
            (361, 1, "60", "absent", 0),
            (300, 2, "9", "positive", 1),
        ]
        hist, _ = p.aggregate(gaps, {"p9": {}, "p60": {}, "price": {}})
        self.assertEqual(hist[25, "P", 2, 120, 2, 2, 2], 1)
        self.assertEqual(hist[25, "P", 1, 60, 0, 0, 0], 1)
        self.assertEqual(hist[25, "Q", 1, 60, 1, 1, 1], 1)
        self.assertEqual(sum(v for k, v in hist.items() if k[:2] == (25, "Q")), 1)
