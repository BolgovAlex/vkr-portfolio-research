import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r182 import feed
from r182.results.astra import api, run


def synthetic(c, u, p, z, r, missing):
    parts = dict(zip("CUPZR", map(D, (c, u, p, z, r)), strict=True))
    counts = dict(transferred=1, transfer_unknown=1, censored=0, missing=missing,
                  zero=1, positive=2)
    return feed.Book("H", parts, {"ALL": feed.Scope("ALL", 137, counts, {}, {})})


class TestFrontier(unittest.TestCase):
    def test_published_books(self):
        study = api.study()
        unit = Q(1, 10**8)
        for book in feed.cases():
            c, u, p = (Q(book.parts[k]) for k in "CUP")
            for t in feed.LEVELS:
                r = api.frontier(book, t)
                self.assertEqual(study["books"][book.key][str(t)], r)
                self.assertEqual(Q(r["ceiling_pct"]), c + u + p)
                self.assertEqual(Q(r["gap_pp"]), t - c)
                self.assertEqual(r["best_status"], "POSSIBLE")
                self.assertEqual(r["price_only_status"], "IMPOSSIBLE" if t == 99 else "POSSIBLE")
                for name, credit in (("price_only_pct", 0), ("best_pct", u)):
                    # Проверка требуемого вклада подстановкой в исходные доли
                    reached = c + credit + p * Q(r[name]) / 100
                    self.assertLessEqual(abs(reached - t), p * unit / 200)
                    low, high = (Q(r["bounds"][name][edge]) for edge in ("low", "high"))
                    self.assertLessEqual(c + credit + p * low / 100, t)
                    self.assertGreaterEqual(c + credit + p * high / 100, t)
        self.assertEqual(study["books"]["B"]["95"]["best_pct"], "69.07322124")
        self.assertEqual(study["books"]["H"]["99"]["need_u_pp"], "1.30211800")

    def test_group_before_rounding(self):
        s = api.study()
        for g in ("HBM", "HBME"):
            for t in ("90", "95", "99"):
                r = s["groups"][g][t]
                self.assertEqual(r["best_binding"], ["E" if (t, g) == ("99", "HBME") else "B"])
                self.assertEqual(r["price_only_binding"], ["H" if t == "99" else "B"])
                for mode in ("best", "price_only"):
                    key = mode + "_pct"
                    k, = r[mode + "_binding"]
                    bound = s["books"][k][t]["bounds"][key]
                    self.assertEqual(r["bounds"][key], bound)
                    for other in set(g) - {k}:
                        other_bound = s["books"][other][t]["bounds"][key]
                        self.assertGreater(Q(bound["low"]), Q(other_bound["high"]))

    def test_endpoints(self):
        # Внешняя оценка по концам допусков, включая изменение знаменателя
        b = synthetic(85, 5, 5, 2, 3, 1)
        eps = Q(feed.PP)
        for mode, base, n in (("best_pct", 90, 2), ("price_only_pct", 85, 1)):
            bounds = api.frontier(b, 95)["bounds"][mode]
            lo, hi = Q(bounds["low"]), Q(bounds["high"])
            self.assertLessEqual(lo, 100 * (95 - base - n * eps) / (5 + eps))
            self.assertGreaterEqual(hi, 100 * (95 - base + n * eps) / (5 - eps))
        self.assertEqual(api.frontier(b, 95)["best_status"], "UNCERTAIN")
        self.assertEqual(api.frontier(b, 99)["best_status"], "IMPOSSIBLE")
        exact = {k: (Q(x),) * 3 for k, x in b.parts.items()}
        amounts, info = api._solve(exact, 95)
        self.assertEqual(info["best_status"], "POSSIBLE")
        self.assertEqual(amounts["best_pct"], (100, 100, 100))
        self.assertEqual(amounts["price_only_pct"][0], 200)
        self.assertEqual(info["price_only_status"], "IMPOSSIBLE")
        self.assertEqual(api._solve(exact, 85)[1]["best_status"], "ALREADY")

    def test_zero_denominator(self):
        b = synthetic(89, 3, 0, 3, 5, 0)
        r = api.frontier(b, 90)
        self.assertEqual(r["denominator_note"], "P_ZERO")
        self.assertIsNone(r["price_only_pct"])
        self.assertIsNone(r["best_pct"])
        self.assertEqual((r["best_status"], r["price_only_status"]), ("POSSIBLE", "IMPOSSIBLE"))
        self.assertEqual(api.frontier(b, 95)["best_status"], "IMPOSSIBLE")
        small = api.frontier(synthetic(89, 3, 0, 3, 5, 1), 90)
        self.assertEqual(small["denominator_note"], "P_MAY_APPROACH_ZERO")
        self.assertIsNone(small["bounds"]["price_only_pct"]["high"])
        self.assertGreater(Q(small["bounds"]["price_only_pct"]["low"]), 100)
        raw = {"H": api._solve(api._masses(b), 90),
               "B": api._solve(api._masses(feed.book("B")), 90)}
        group = api._group(raw, "HB", 90)
        self.assertEqual(group["best_binding"], ["B"])
        self.assertEqual(group["price_only_status"], "IMPOSSIBLE")
        self.assertIsNone(group["price_only_pct"])

    def test_invalid_inputs_and_cli(self):
        b = feed.book("H")
        for t in (91, "90", D(90), True):
            with self.assertRaises(ValueError):
                api.frontier(b, t)
        with self.assertRaises(ValueError):
            api.frontier(replace(b, parts=dict(b.parts, C=D(100))), 95)
        with TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], tmp]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(Path(tmp).iterdir()))
