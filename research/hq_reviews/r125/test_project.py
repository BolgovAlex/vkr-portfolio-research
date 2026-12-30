"""Минимальные случаи до чтения исходного файла"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pairs
import project


class TestPair(unittest.TestCase):
    def test_calendar(self):
        dates = pairs.signals()
        self.assertEqual(len(dates), 300)
        self.assertEqual(pairs.span(dates[0])[::59], ["1991-11-29", "1996-10-31"])
        self.assertEqual(len(pairs.span(dates[-1])), 359)
        self.assertEqual(pairs.span(dates[-1])[-1], "2021-09-30")
        with self.assertRaises(ValueError):
            pairs.span("1997-01-02")

    def test_quality(self):
        self.assertEqual(project.point(None), ("MISSING", None))
        for source in ("carried-patch", "other"):
            self.assertEqual(project.point({"source": source}), ("EXCLUDED", None))
        for bad in (None, float("nan"), -1, 0):
            self.assertIsNone(
                project.point({"source": "yahoo", "close": 1, "adj_close": bad})[1]
            )

    def test_pair(self):
        old = {t: True for t in "ABCDEFG"}
        new = dict(old)
        del new["B"]
        new["G"] = False
        old["C"] = False
        left = {k: ("wiki", 2.0) for k in old}
        right = {k: ("wiki", 2.0) for k in old}
        right["A"] = ("wiki", 3.0)
        right["D"] = ("yahoo", 2.0)
        ev = [{"ticker": "E"}]
        result = project.pack("s", "e", old, new, {"s": left, "e": right}, ev)
        self.assertEqual(
            [r[-1] for r in result["rows"]], [1.5, None, None, None, None, 1.0, None]
        )

        def base(keys):
            return [{"ticker": k, "observed": v} for k, v in keys.items()]

        self.assertEqual(
            result, project.reference("s", "e", base(old), base(new), left, right, ev)
        )
