import unittest

import prepare as prep
import project


class Tests(unittest.TestCase):
    def test_return_after_absence(self):
        periods = project.spans(
            [("T", "1970-01-01", "1980-01-01"), ("T", "1981-01-01", "1981-02-01")]
        )
        self.assertIsNone(project.lib.membership(periods["T"], "1980-01-01"))
        self.assertEqual(
            project.lib.membership(periods["T"], "1981-01-01"), "1981-01-01"
        )
        self.assertIsNone(project.lib.membership(periods["T"], "1981-02-01"))

    def test_overlap(self):
        with self.assertRaises(ValueError):
            project.spans(
                [("T", "1970-01-01", "1980-01-01"), ("T", "1979-01-01", "1981-02-01")]
            )

    def test_dated_suffix(self):
        def at(right):
            spans = project.spans([("T", "1970-01-01", right)])["T"]
            return project.lib.membership(spans, "1972-01-31")

        self.assertEqual(at("1973-01-01"), at("2020-12-01"))

    def test_cutoff(self):
        book = {("A", "s")}
        self.assertIsNone(prep.common(book, [book] * 60))
        self.assertEqual(prep.common(book, [book] * 60 + [set()]), book)
        self.assertEqual(prep.common(book, [book] * 59 + [set(), book]), set())
        self.assertIsNone(prep.common(book, [None] + [book] * 60))

    def test_new_spell(self):
        self.assertEqual(prep.common({("A", "s2")}, [{("A", "s1")}] * 61), set())

    def test_one_date(self):
        with self.assertRaises(ValueError):
            prep.compare(
                {"S": {"signal": "2001-02-28"}}, {"S": {"signal": "2001-02-27"}}
            )

    def test_future_price_isolated(self):
        date = "1999-12-31"
        mark = {
            "signal": date,
            "series": "a" * 16,
            "spell": "f" * 16,
            "history_adj": "253",
            "history_close": "253",
            "history_bars": "0",
            "conflict": "0",
            "sources253": "1",
            "mom21_group": "1",
            "mom252_group": "3",
            "vol63_group": "4",
        }
        now = {"S": mark}
        future = {
            "signal": date,
            "next_session": "2000-01-03",
            "month_end": "2000-01-31",
            "close_next": "1",
            "close_end": "1",
            "adj_end": "1",
            "same_source_end": "1",
            "member_end": "1",
        }
        keys = prep.pset(now)
        self.assertTrue(prep.mature(now, {"S": future}, future["month_end"], keys))
        future["member_end"] = "0"
        self.assertFalse(prep.mature(now, {"S": future}, future["month_end"], keys))
        self.assertEqual(keys, prep.pset(now))
        with self.assertRaises(ValueError):
            prep.mature(now, {}, future["month_end"], keys)

    def test_lesson(self):
        a, b = prep.lesson()
        self.assertEqual(len(a), 300)
        self.assertEqual([r["month"] for r in a], [r["month"] for r in b])
        self.assertTrue(
            all(set(r) == {"h", "b", "mark_a", "mark_b", "month"} for r in a)
        )
        self.assertEqual(sum(r["unit_b"] > 0 for r in b), 50)
