from dataclasses import replace
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r179 import feed
from r179.results.sol_2.api import _drawdown, asof, statement, study


class StatementTests(unittest.TestCase):
    def test_year_transfers_signals_once_and_retains_peak(self):
        r = study()
        self.assertEqual([(c["book"], c["signal"]) for c in r["cases"]],
                         [(book, signal) for signal in feed.SIGNALS for book in feed.BOOKS])
        expected = {
            "H": ("114999.320470", "1172.12242340", "908.88864216", "2020-01-28", "263.23378124"),
            "B": ("118832.423814", "971.46756965", "768.83708893", "2020-02-14", "202.63048073"),
            "M": ("114743.558103", "1108.46598421", "837.43757776", "2020-01-28", "271.02840645"),
        }
        for book, annual in r["annual"].items():
            with self.subTest(book=book):
                self.assertEqual(annual["transitions"], 252)
                dates = [annual["opening"]["date"], *(row["date"] for row in annual["rows"])]
                self.assertEqual(len(dates), len(set(dates)))
                self.assertEqual(annual["opening"]["nav_usd"], "100000.000000")
                self.assertEqual(annual["closing"]["date"], feed.END)
                self.assertEqual((
                    annual["closing"]["nav_usd"], annual["drawdown_bp"],
                    annual["max_local_drawdown_bp"], annual["peak"], annual["excess_over_local_bp"],
                ), expected[book])
                self.assertEqual(annual["trough"], "2020-03-23")
                self.assertEqual(annual["max_local_peak"], "2020-03-04")
                detail = annual["at_annual_trough"]
                self.assertTrue(detail["carried_peak"])
                self.assertEqual(detail["signal"], "2020-02-28")
                self.assertEqual(detail["extra_drawdown_bp"], annual["excess_over_local_bp"])
                periods = [c["result"] for c in r["cases"] if c["book"] == book]
                self.assertEqual(annual["rows"], [row for c in periods for row in c["rows"]])
                for a, b in zip(periods, periods[1:]):
                    self.assertEqual(a["closing"], b["opening"])

    def test_signal_and_before_cutoff_ignore_future_rows_and_deals(self):
        p = feed.period("B", "2020-05-29")
        signal = asof(p, p.signal)
        self.assertEqual(signal["nav_usd"], feed.fmt(feed.snapshot("B", p.signal).opening.nav))
        self.assertEqual(asof(replace(p, trades=(object(),), days=()), p.signal), signal)
        prior_day = "2020-06-11"
        base = asof(p, prior_day)
        permitted = tuple(row for row in p.days if row.date <= prior_day)
        future_damaged = replace(p, days=permitted + (object(),), trades=(object(),))
        self.assertEqual(asof(future_damaged, prior_day), base)
        self.assertEqual(base["phase"], "MODEL")
        self.assertEqual(asof(p, "2020-06-12")["phase"], "PLAN_CLOSE_3")

    def test_missing_and_duplicate_closings_fail_closed(self):
        p = feed.period("H", "2020-02-28")
        missing = p.days[len(p.days) // 2]
        without = replace(p, days=tuple(row for row in p.days if row.date != missing.date))
        with self.assertRaises(ValueError):
            asof(without, missing.date)
        with self.assertRaises(ValueError):
            asof(p, "2020-03-28")
        with self.assertRaisesRegex(ValueError, "Пропуск"):
            statement(without)
        with self.assertRaisesRegex(ValueError, "повтор"):
            statement(replace(p, days=(p.days[0],) + p.days))

    def test_local_balance_and_no_second_trade_gap(self):
        p = feed.period("H", "2020-02-28")
        report = statement(p)
        self.assertEqual(statement(replace(p, trades=(object(),))), report)
        self.assertEqual((report["drawdown_bp"], report["peak"], report["trough"]),
                         ("908.88864216", "2020-03-04", "2020-03-23"))
        self.assertEqual(report["opening"], asof(p, p.signal))
        self.assertEqual(report["closing"], asof(p, p.closing.date))
        self.assertEqual(len(report["rows"]), report["transitions"])
        self.assertEqual(report["closing"]["nav_usd"],
                         feed.fmt(p.closing.nav))
        wrong = replace(p.days[0], closing=replace(p.days[0].closing, pending=p.days[0].closing.pending + Q(1)))
        with self.assertRaisesRegex(ValueError, "Состав NAV"):
            statement(replace(p, days=(wrong,) + p.days[1:]))

    def test_earliest_tied_peak_and_trough(self):
        bs = tuple(
            feed.Balance(f"2020-01-{i:02}", Q(v), Q(0), Q(0), Q(0), Q(v))
            for i, v in enumerate((100, 100, 90, 90), 1)
        )
        self.assertEqual(_drawdown(bs), (Q(1, 10), "2020-01-01", "2020-01-03"))
        self.assertEqual(_drawdown(bs[:2]), (Q(0), "2020-01-01", "2020-01-01"))
