import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r179 import feed
from r179.results.astra import api, run


def sample(book, opening, price, earned=0, commission=0, unexplained=0):
    def balance(day, amount):
        return feed.Balance(day, Q(amount), Q(0), Q(0), Q(0), Q(amount))

    start = balance("2020-06-11", opening)
    end = balance("2020-06-12", opening + price + earned - commission + unexplained)
    day = feed.Day(end, Q(price), Q(earned), Q(commission), Q(unexplained))
    return feed.Period(feed.Snapshot(book, start.date, start, ()), (), (day,))


def growth(periods):
    # Независимый контроль через разность логарифмов граничных NAV
    x = periods[0].snap.opening.nav
    y = periods[-1].closing.nav
    return (D(y.numerator).ln() - D(y.denominator).ln()
            - D(x.numerator).ln() + D(x.denominator).ln()) * 10000


class TestArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = api.study()

    def test_annual(self):
        annual = self.report["annual"]
        bh = annual["B-H"]
        self.assertEqual((bh["change_usd"], bh["log_bp"]), ("3833.103344", "327.88078029"))
        self.assertEqual(bh["usd"], dict(price="4408.830000", earned="-491.845000",
                                         fee="-83.881656", unexplained="0.000000"))
        self.assertEqual(bh["bp"], dict(price="382.14190286", earned="-46.93557743",
                                        fee="-7.32554514", unexplained="0.00000000"))
        for pair in feed.PAIRS:
            r = annual[pair]
            self.assertEqual(r["different_signals"], [])
            largest = "earned" if pair == "H-M" else "price"
            self.assertEqual((r["largest_usd"], r["largest_bp"]), (largest, largest))
            self.assertEqual(r["plan_close_3_days"], 140)
            self.assertEqual(r["phase"], "PLAN_CLOSE_3")
            a, b = pair.split("-")
            left = tuple(feed.period(a, d) for d in feed.SIGNALS)
            right = tuple(feed.period(b, d) for d in feed.SIGNALS)
            self.assertEqual(sum(Q(v) for v in r["usd"].values()),
                             left[-1].closing.nav - right[-1].closing.nav)
            with localcontext() as ctx:
                ctx.prec = 60
                self.assertEqual(r["log_bp"], feed.fmt(growth(left) - growth(right), 8))

    def test_signal_intervals(self):
        cases = self.report["cases"]
        expected = [(s, k) for s in feed.SIGNALS for k in feed.PAIRS]
        self.assertEqual([(c["signal"], c["pair"]) for c in cases], expected)
        opposite_fees = []
        for pair in feed.PAIRS:
            rows = [c["result"] for c in cases if c["pair"] == pair]
            annual = self.report["annual"][pair]
            self.assertEqual([x["end"] for x in rows], [*feed.SIGNALS[1:], feed.END])
            self.assertEqual(rows[5]["plan_close_3_days"], 13)
            for x in rows:
                a, b = (feed.period(book, x["start"]) for book in pair.split("-"))
                self.assertEqual(x["phase"], feed.phase(x["end"]))
                price_delta = sum(d.price for d in a.days) - sum(d.price for d in b.days)
                paid_delta = sum(t.fee for t in b.trades) - sum(t.fee for t in a.trades)
                self.assertEqual(Q(x["usd"]["price"]), price_delta)
                self.assertEqual(Q(x["usd"]["fee"]), paid_delta)
                if paid_delta * Q(x["bp"]["fee"]) < 0:
                    opposite_fees.append((pair, x["start"]))
            for key in api.KEYS:
                self.assertEqual(sum(Q(x["usd"][key]) for x in rows), Q(annual["usd"][key]))
                # Только для суммы уже округленных 12 строк и одного годового ответа
                error = sum(D(x["bp"][key]) for x in rows) - D(annual["bp"][key])
                self.assertLessEqual(abs(error), D("0.000000065"))
        self.assertEqual(opposite_fees, [("H-M", "2020-06-30"), ("B-M", "2020-03-31")])

    def test_adjacent_only(self):
        paths = [tuple(feed.period(book, s) for s in feed.SIGNALS[:3]) for book in "BH"]
        a, b = paths
        r = api.attribution(a[:2], b[:2])
        self.assertEqual((r["start"], r["end"]), (feed.SIGNALS[0], feed.SIGNALS[2]))
        self.assertEqual(r["phase"], "MODEL")
        bad = replace(a[0], days=a[0].days[1:])
        for left, right in (((), ()), (a, a), (a, b[:1]), (a[::2], b[::2]),
                            (a[:1], b[1:2]), ((bad,), b[:1])):
            with self.assertRaises(ValueError):
                api.attribution(left, right)


class TestLimits(unittest.TestCase):
    def test_cancellation(self):
        left = sample("B", 100, 4, earned=3, commission=8, unexplained=1)
        right = sample("H", 100, 0)
        r = api.attribution((left,), (right,))
        self.assertEqual((r["change_usd"], r["log_bp"]), ("0.000000", "0.00000000"))
        self.assertEqual(r["bp"], dict(price="400.00000000", earned="300.00000000",
                                       fee="-800.00000000", unexplained="100.00000000"))
        self.assertEqual(r["usd"]["unexplained"], "1.000000")
        bad = replace(left, days=(replace(left.days[0], unexplained=Q(0)),))
        with self.assertRaises(ValueError):
            api.attribution((bad,), (right,))

    def test_signs_before_rounding(self):
        r = api.attribution((sample("B", 1000, 10),), (sample("H", 100, 9),))
        self.assertEqual(r["change_usd"], "1.000000")
        self.assertLess(D(r["log_bp"]), 0)
        self.assertTrue(r["sign_diff"])
        tiny = Q(1, 10**18)
        r = api.attribution((sample("B", 1000, 2 * tiny),), (sample("H", 100, tiny),))
        self.assertEqual((D(r["change_usd"]), D(r["log_bp"])), (0, 0))
        self.assertTrue(r["sign_diff"])

    def test_cli_stop(self):
        with TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], tmp]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(Path(tmp).iterdir()))
