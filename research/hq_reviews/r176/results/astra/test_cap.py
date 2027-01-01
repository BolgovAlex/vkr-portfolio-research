import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r176 import feed
from r176.results.astra import api, run


def after(state, order, qty):
    quote = dict(price=order["limit"], size=qty)
    fill = feed.execute(order, order["qty"], quote)
    return feed.book(state, fill)


def risk(state, prices):
    return feed.measure(state, prices, feed.old.laws())["ROBUST"]


class TestCap(unittest.TestCase):
    def test_summary_and_cash_separation(self):
        self.assertEqual(api.study(), dict(
            primary_cap=[79, 79, 64, 64], first_cut_k=[66, 66, 66, 64],
            max_overstatement=0,
        ))
        for k, cash_size, ceiling in ((40, 78, 79), (80, 38, 64)):
            state, prices, order = feed.before_m(k, False, 0)
            self.assertEqual(feed.submit(state, order), cash_size)
            self.assertEqual(api.cap(state, prices, order), ceiling)

    def test_grid_against_book_and_measure(self):
        # Раннее зачисление позволяет проверить даже соседнее исполнение
        order: dict
        cuts, raw_differences = [], []
        for bp in feed.BPS:
            reduced = raw = 0
            for k in range(81):
                s, p, order = feed.before_m(k, True, bp)
                n = api.cap(s, p, order)
                self.assertIs(type(n), int)
                self.assertTrue(0 <= n <= order["qty"])
                self.assertLessEqual(risk(after(s, order, n), p), Fraction(1, 20))
                if n < order["qty"]:
                    reduced += 1
                    self.assertGreater(risk(after(s, order, n + 1), p), Fraction(1, 20))
                # Зачисление меняет кассу, но не стоимость и не потолок ES
                self.assertEqual(n, api.cap(*feed.before_m(k, False, bp)))
                mark = 100 * feed.UNIT
                available = Fraction(95, 121) * feed.nav(s, p) - (640 + k) * mark
                premium = (10_000 + bp) * 10_010 - mark
                static = available // mark
                exact = available // (mark + Fraction(95, 121) * premium)
                self.assertEqual(n, min(static, 79))
                self.assertEqual(n, min(exact, 79))
                self.assertIn(static - exact, (0, 1))
                raw += static != exact
            cuts.append(reduced)
            raw_differences.append(raw)
        self.assertEqual(cuts, [15, 15, 15, 17])
        self.assertEqual(raw_differences, [0, 0, 0, 47])

    def test_partials_at_every_order(self):
        snapshot: dict = feed.first(80)
        state: dict = snapshot["state"]
        prices = feed.old.marks(1)
        # Текущее состояние после поступления трех продаж
        for key in ("sale_A", "sale_B", "sale_C"):
            state = feed.post(state, dict(kind="pay", id=key))
        for order in feed.buys(100):
            saved = deepcopy((state, prices, order))
            n = api.cap(state, prices, order)
            self.assertEqual((state, prices, order), saved)
            for q in range(n + 1):
                self.assertLessEqual(risk(after(state, order, q), prices), Fraction(1, 20))
            state = after(state, order, n)
        self.assertEqual(state["qty"]["M"], 62)

    def test_equality_and_one_micro_dollar(self):
        # Искусственный граничный снимок. После 59 M акции 77900 USD, NAV 99220 USD
        s, p, order = feed.before_m(80, True, 100)
        s["cash"] = 27_184_959_000
        self.assertEqual(api.cap(s, p, order), 59)
        at_limit = after(s, order, 59)
        self.assertEqual(risk(at_limit, p), Fraction(1, 20))
        self.assertEqual(api.cap(at_limit, p, order), 0)
        s["cash"] -= 1
        self.assertEqual(api.cap(s, p, order), 58)
        self.assertEqual(api._static(s, p, order), 59)
        above = after(s, order, 59)
        self.assertGreater(risk(above, p), Fraction(1, 20))
        with self.assertRaises(ValueError):
            api.cap(above, p, order)

    def test_bad_order_or_mark(self):
        s, p, order = feed.before_m(40, True, 1)
        for edit in (dict(qty=True), dict(qty=-2), dict(qty=0), dict(limit=0),
                     dict(limit=True), dict(limit=10000.0), dict(name="ZZ"), dict(id="")):
            with self.assertRaises(ValueError):
                api.cap(s, p, {**order, **edit})
        for name in ("M", "I"):
            marks = p.copy()
            del marks[name]
            with self.assertRaises(ValueError):
                api.cap(s, marks, order)

    def test_cli_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], out]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(out.iterdir()))
