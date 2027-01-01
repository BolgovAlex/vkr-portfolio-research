from dataclasses import replace
from fractions import Fraction
from itertools import groupby
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r180 import feed


class CompareTest(unittest.TestCase):
    def test_calendar_counts_and_exact_gap(self):
        cases = tuple(feed.cases())
        report = api.study()
        self.assertEqual([case["pair"] for case in report["cases"]], ["H-M1", "H-M3", "H-M10"])
        self.assertEqual([case["result"]["opposite"] for case in report["cases"]], [133, 251, 121])
        self.assertEqual([case["result"]["execution"]["opposite"] for case in report["cases"]], [8, 15, 5])
        for pair, case in zip(cases, report["cases"], strict=True):
            with self.subTest(pair=pair.key):
                result = case["result"]
                signed = {
                    h.date: (h.nav - m.nav, h.cash - m.cash)
                    for h, m in zip(pair.h.daily, pair.m.daily, strict=True)
                }
                opposed = [
                    day for day, (nav, cash) in signed.items()
                    if (nav > 0 > cash) or (cash > 0 > nav)
                ]
                executions = {
                    row["after_trade"]["execution_session"]
                    for row in pair.h.decisions.values()
                }
                self.assertEqual(result["dates"], 503)
                self.assertEqual([r["date"] for r in result["rows"]], list(signed))
                self.assertEqual([r["date"] for r in result["rows"] if r["opposite"]], opposed)
                self.assertEqual(result["opposite"], len(opposed))
                self.assertEqual(result["first"], next(iter(opposed), None))
                self.assertEqual(result["last"], next(reversed(opposed), None))
                self.assertEqual(result["execution"]["calendar"], sorted(executions))
                self.assertEqual(result["execution"]["dates"], 25)
                self.assertEqual(result["execution"]["opposite_dates"], [d for d in opposed if d in executions])

                lengths = [
                    len(tuple(group))
                    for on, group in groupby(signed, key=set(opposed).__contains__) if on
                ]
                self.assertEqual(
                    result["longest"]["dates"] if result["longest"] else 0,
                    max(lengths, default=0),
                )
                witness = result["max_gap"]
                worst = max(signed, key=lambda day: abs(signed[day][0] - signed[day][1]))
                self.assertEqual(witness["date"], worst)
                self.assertEqual(Fraction(*witness["gap_exact"]), signed[worst][0] - signed[worst][1])
                terminal = api.point(pair, feed.END)
                self.assertEqual(result["terminal"], terminal)
                opening = result["opening"]
                self.assertEqual(opening["h"]["nav_usd"], "100000.000000")
                self.assertEqual(opening["m"]["nav_usd"], "100000.000000")
                self.assertEqual(result["nav_growth_diff_usd"], terminal["nav_usd"])
                h, m = pair.h.end, pair.m.end
                self.assertEqual(h.nav - m.nav, sum(
                    getattr(h, field) - getattr(m, field) for field in ("cash", "sales", "rights", "equity")
                ))

    def test_missing_and_inconsistent_closes_stop(self):
        pair = feed.pair("M3")
        n = 30
        day = pair.m.daily[n].date
        shortened = replace(pair, m=replace(pair.m, daily=pair.m.daily[:n] + pair.m.daily[n + 1:]))
        with self.assertRaises(ValueError):
            api.path(shortened)
        with self.assertRaises(ValueError):
            api.point(shortened, day)
        with self.assertRaises(ValueError):
            api.point(pair, "2019-03-30")

        bad = replace(pair.m.daily[n], nav=pair.m.daily[n].nav + Fraction(1, 10**8))
        invalid = replace(pair, m=replace(pair.m, daily=pair.m.daily[:n] + (bad,) + pair.m.daily[n + 1:]))
        with self.assertRaises(ValueError):
            api.point(invalid, day)

    def test_strict_sign_and_tied_extreme_before_rounding(self):
        small = Fraction(1, 10**8)

        def diff(day, cash, nav):
            m = feed.Balance(day, 100, 0, 0, 100, 200)
            h = feed.Balance(day, 100 + cash, 0, 0, 100 + nav - cash, 200 + nav)
            return api._compare(h, m)

        days = ("2000-01-03", "2000-01-04", "2000-01-05", "2000-01-06")
        rows = (
            diff(days[0], -small, small),
            diff(days[1], 0, small),
            diff(days[2], small, -small),
            diff(days[3], 0, 0),
        )
        result = api._summarize(rows)
        self.assertEqual(result["opposite"], 2)
        self.assertEqual((result["first"], result["last"]), (days[0], days[2]))
        self.assertEqual(result["ties"], {"nav": [days[3]], "cash": [days[1], days[3]]})
        self.assertEqual(result["max_opposite_gap"]["date"], days[0])
        self.assertEqual(result["max_opposite_gap"]["gap_exact"], [1, 50_000_000])
        self.assertEqual(api._runs(rows), [
            {"start": days[0], "end": days[0], "dates": 1},
            {"start": days[2], "end": days[2], "dates": 1},
        ])
        tied = api._summarize(rows[1:2])
        self.assertIsNone(tied["max_opposite_gap"])
        self.assertEqual(tied["opposite_reason"], "NO_OPPOSITE_SIGNS")
