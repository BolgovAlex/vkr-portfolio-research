import io
import unittest

import extract as e
import prepare as p


class Checks(unittest.TestCase):
    def test_intervals(self):
        def read(lines):
            return e.intervals(io.StringIO("ticker,start_date,end_date\n" + lines))

        spans = read("A,1996-01-02,2000-02-01\nA,2001-01-03,\n")["A"]
        self.assertEqual(e.membership(spans, "1996-01-02"), "1996-01-02")
        self.assertIsNone(e.membership(spans, "2000-02-01"))
        self.assertEqual(e.membership(spans, "2001-01-03"), "2001-01-03")
        with self.assertRaises(ValueError):
            read("A,1996-01-02,\nA,1997-01-02,\n")

    def test_ties(self):
        self.assertEqual(e.quantiles([1, 2, 3, None, 4, 5]), [1, 2, 3, None, 4, 5])
        self.assertEqual(e.quantiles([1, 1, 3, 4, 5]), [2, 2, 3, 4, 5])
        self.assertEqual(e.quantiles([None]), [None])

    def test_bound(self):
        r = dict(
            series="0" * 16,
            spell="1" * 16,
            history_close=253,
            history_adj=252,
            history_bars=0,
            sources253=1,
            conflict="0",
            mom21_group="1",
            mom252_group="",
            vol63_group="3",
        )
        self.assertEqual(p.inspect(r), (True, False, False, False))
        for bad in (
            dict(mom252_group="4"),
            dict(history_close=251),
            dict(vol63_group=""),
            dict(conflict="1"),
        ):
            with self.assertRaises(ValueError):
                p.inspect({**r, **bad})

    def test_labels(self):
        s = dict(
            signal="2021-11-30",
            series="0" * 16,
            spell="1" * 16,
            history_close=1,
            history_adj=1,
            history_bars=0,
            sources253=1,
            conflict="0",
            mom21_group="",
            mom252_group="",
            vol63_group="",
        )
        a = dict(
            signal=s["signal"],
            series=s["series"],
            next_session="2021-12-01",
            month_end="2021-12-31",
            close_next="0",
            close_end="1",
            adj_end="1",
            same_source_end="1",
            member_end="0",
        )
        cal = [
            dict(r, intervals=("1" if r["signal"] == s["signal"] else ""))
            for r in p.rows(p.REF / "calendar.csv")
        ]

        def check(sigs, later):
            return list(p.counts(cal, sigs, later))

        self.assertEqual(check([s], [a])[-2][-2:], [0, 1])
        for sigs, later in (
            ([s, s], [a]),
            ([s], []),
            ([s], [a, a]),
            ([s], [dict(a, signal="2021-11-29")]),
            ([s], [dict(a, month_end="2022-01-01")]),
        ):
            with self.assertRaises(ValueError):
                check(sigs, later)

    def test_projections(self):
        for name, expected in [("series", e.MASK), ("after", e.LATER)]:
            row = next(p.rows(p.REF / f"{name}.csv.gz"))
            self.assertEqual(list(row), expected.split())
        self.assertFalse(
            any(
                c in e.MASK.split()
                for c in ("next_session", "close_end", "member_end", "month_end", "ticker")
            )
        )
