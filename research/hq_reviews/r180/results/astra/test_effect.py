import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r180 import feed
from r180.results.astra import api, run


def factors(book: feed.Book) -> tuple[Q, Q, Q]:
    nav = {x.date: x.nav for x in book.daily}
    first = book.schedule[0][0]
    last = book.schedule[-1][1]
    return (nav[first] / book.daily[0].nav,
            prod((nav[b] / nav[a] for a, b in book.schedule), start=Q(1)),
            book.end.nav / nav[last])


class TestEffect(unittest.TestCase):
    def test_growth_factors(self):
        with localcontext() as ctx:
            ctx.prec = 70
            for p in feed.cases():
                r = api.effect(p)
                sections = [x / y for x, y in zip(factors(p.h), factors(p.m), strict=True)]
                full = (p.h.end.nav / p.h.daily[0].nav) / (p.m.end.nav / p.m.daily[0].nav)
                self.assertEqual(prod(sections), full)
                self.assertEqual(sections[-1], 1)
                self.assertEqual(r["intervals"], 24)
                for key, ratio in zip(("opening_bp", "periods_bp", "tail_bp", "full_bp"),
                                      (*sections, full), strict=True):
                    value = 10000 * (D(ratio.numerator).ln() - D(ratio.denominator).ln())
                    self.assertEqual(feed.fmt(value), r[key])
                self.assertEqual(r["tail_bp"], "0.00000000")
                self.assertNotEqual(r["opening_bp"], "0.00000000")

    def test_published_bounds(self):
        rows = api.study()["cases"]
        self.assertEqual([x["pair"] for x in rows], ["H-M1", "H-M3", "H-M10"])
        for row, p in zip(rows, feed.cases(), strict=True):
            r = row["result"]
            source = p.stats["monthly_inference"]
            self.assertEqual(r["monthly_bp"], feed.fmt(10000 * source["monthly_log_effect"]))
            self.assertEqual(r["delta_bp"], "4.15628459")
            self.assertEqual(r["annual_relative_pct"], feed.fmt(100 * source["annual_relative_effect"]))
            self.assertEqual(list(r["blocks"]), ["6", "3", "12"])
            for key, b in r["blocks"].items():
                saved = source["intervals_by_block_months"][key]
                limits = saved["monthly_log_interval"]
                self.assertEqual(Q(*b["radius_monthly_exact"]), max(abs(Q(x)) for x in limits))
                self.assertFalse(b["radius_included"])
                for side, bound, annual in zip(("lower", "upper"), limits,
                                               saved["annual_relative_interval"], strict=True):
                    self.assertEqual(b[side + "_bp"], feed.fmt(10000 * bound))
                    self.assertEqual(b[side + "_annual_pct"], feed.fmt(100 * annual))
                self.assertEqual(b["verdict"], "EQUIVALENT" if p.key == "H-M1" else "UNDECIDED")
        main = rows[0]["result"]["blocks"]["6"]
        self.assertEqual(main["radius_monthly_exact"], [10479393158708171, 10**20])
        self.assertEqual(main["equivalence_margin_bp"], "3.10834528")

    def test_strict_boundaries(self):
        with localcontext() as ctx:
            ctx.prec = 70
            d = D("1.005").ln() / 12
            zero = D(0)
            for mean, lo, hi, verdict in (
                (d, d / 2, 2 * d, "H_THRESHOLD"),
                (-d, -2 * d, -d / 2, "CONTROL"),
                (d, zero, 2 * d, "UNDECIDED"),
                (-d, -2 * d, zero, "UNDECIDED"),
                (zero, -d, d / 2, "UNDECIDED"),
                (zero, -d / 2, d, "UNDECIDED"),
                (zero, -d.next_minus(), d.next_minus(), "EQUIVALENT"),
            ):
                self.assertEqual(api._verdict(mean, lo, hi, d), verdict)

            # При выводе радиусы совпадут, но точное касание исключено
            raw = feed.pair("M1").stats["monthly_inference"]["intervals_by_block_months"]["6"]
            radius = D("0.00010479393158708171")
            touch = api._block(zero, raw, radius)
            inside = api._block(zero, raw, radius.next_plus())
            self.assertEqual(touch["equivalence_margin_bp"], inside["equivalence_margin_bp"])
            self.assertEqual((touch["verdict"], inside["verdict"]), ("UNDECIDED", "EQUIVALENT"))

    def test_invalid_archive(self):
        p = feed.pair("M3")
        rows = p.stats["complete_post_execution_periods"]
        for s in (dict(p.stats, complete_post_execution_periods=rows[1:]),
                  dict(p.stats, full_log_wealth_difference="0"),
                  dict(p.stats, initial_cash_to_first_execution_log_difference="0")):
            with self.assertRaises(ValueError):
                api.effect(replace(p, stats=s))
        with self.assertRaises(ValueError):
            api._verdict(D(0), D(1), D(0), D(1))

    def test_cli_stop(self):
        with TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], tmp]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(Path(tmp).iterdir()))
