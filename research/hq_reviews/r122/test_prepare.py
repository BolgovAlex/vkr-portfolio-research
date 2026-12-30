import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare as p


class Projection(unittest.TestCase):
    def test_pair(self):
        src = [{"security_id": "A", "date": "d"}]
        v = [{"issue": "1", "date": "d"}]
        self.assertEqual(list(p.pair(src, v, {}, {})), v)
        for left, right in [({"A": "2"}, {}), ({}, {"1": "B"})]:
            with self.assertRaises(ValueError):
                list(p.pair(src, v, left, right))
        with self.assertRaises(ValueError):
            list(p.pair(src, [{"issue": "1", "date": "other"}], {}, {}))
        with self.assertRaises(ValueError):
            list(p.pair(src, [], {}, {}))

    def test_missing(self):
        self.assertIsNone(p.exact("UNKNOWN"))
        self.assertIsNone(p.exact(""))
        self.assertEqual(p.exact("0"), 0)
        self.assertEqual(p.exact("0.91"), p.exact("91/100"))

    def test_two_paths_one_day(self):
        event = {"date": "2020-12-14", "issue": "249"}
        with self.assertRaises(ValueError):
            p.unique([event, event])

    def test_independent_starts(self):
        c = [
            {"year": str(y), "model": "H", "date": d}
            for y, d in [
                (2019, "2019-12-30"),
                (2019, "2019-12-31"),
                (2020, "2019-12-31"),
            ]
        ]
        f = [dict(**c[0], issue="1", qty="3"), dict(**c[1], issue="1", qty="-3")]
        self.assertEqual(list(p.fixture(c, f[:1]))[-1]["year"], "2019")
        rows = list(p.fixture(c, f))
        self.assertEqual((rows[-1]["prior"], rows[-1]["closing"]), (3, 0))
        self.assertEqual(list(p.fixture(c[:1], f[:1])), rows[:1])
        with self.assertRaises(ValueError):
            list(p.fixture(c[:1], f))

    def test_published_rows(self):
        base = p.HERE / "shared"
        self.assertEqual(len(p.get(base / "calendar.csv")), 2280)
        actions = p.unique(p.get(base / "actions.csv"))
        self.assertEqual(actions["137", "2019-02-13"]["rate"], "91/100")
        self.assertEqual(actions["274", "2019-05-31"]["rate"], "UNKNOWN")
        self.assertEqual(actions["274", "2020-10-27"]["split"], "UNKNOWN")
        self.assertEqual(set(actions), set(p.unique(p.get(base / "marks.csv"))))
