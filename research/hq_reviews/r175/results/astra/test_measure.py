import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r175 import feed
from r175.results.astra import api, run


class TestRisk(unittest.TestCase):
    def test_exact_tail_and_summary(self):
        # В смеси 18 к 1 каждый из 760 исходов имеет одну и ту же массу
        h, b = feed.laws()
        worst = sorted(h * 18 + b)[:38]
        factor = Q(-sum(worst), 38 * 10_000)
        self.assertEqual(factor, Q(121, 1900))
        self.assertEqual(api.study(), {
            "factor": "121/1900", "weight_h": "18/19", "stock_limit": "95/121",
            "before": ["13310/474867"] * 2 + ["165/5396"] * 2,
        })

    def test_first_close_and_settlement(self):
        prices = feed.marks(1)
        for k in (0, 40, 80):
            stock = (400 + k) * 100 * feed.UNIT
            fees = (240 + k) * 100 * feed.UNIT // 1000
            exposure = Q(stock, 100_000 * feed.UNIT - fees)
            expected = dict(H=Q(1, 25), B=Q(1, 25), MAX=Q(1, 25),
                            MIX=Q(21, 400), ROBUST=Q(121, 1900))
            for early in (False, True):
                state: dict = feed.before_buys(k, early)
                self.assertEqual(state["fees"], fees)
                saved = deepcopy((state, prices))
                values = api.measure(state, prices, feed.laws())
                self.assertEqual(values, {a: exposure * b for a, b in expected.items()})
                self.assertTrue(all(isinstance(x, Q) for x in values.values()))
                self.assertEqual((state, prices), saved)

    def test_interior_violation_after_purchases(self):
        # Отдельные снимки по контрольному балансу до начисления права I
        for m in (64, 65, 79):
            state: dict = feed.before_buys(80, True)
            state["qty"].update(J=80, K=80, L=80, M=m)
            state["cash"] = 51_868 * feed.UNIT - (240 + m) * 100_100_000
            state["fees"] = (560 + m) * 100_000
            values = api.measure(state, feed.marks(1), feed.laws())
            self.assertLess(values["MAX"], Q(1, 20))
            self.assertLess(values["MIX"], Q(1, 20))
            self.assertEqual(values["ROBUST"] > Q(1, 20), m >= 65)
            if m == 79:
                self.assertEqual(values["ROBUST"], Q(121, 1900) * Q(799000, 999361))

    def test_one_micro_dollar_boundary(self):
        state: dict = feed.initial()
        state["qty"] = dict.fromkeys(feed.NAMES, 0)
        state["qty"]["A"] = 1
        for delta in (-1, 0, 1):
            state["cash"] = 26 * feed.UNIT + delta
            risk = api.measure(state, {"A": 9500}, feed.laws())["ROBUST"]
            self.assertEqual(risk == Q(1, 20), delta == 0)
            self.assertEqual(risk > Q(1, 20), delta < 0)

    def test_empty_and_missing(self):
        state: dict = feed.initial()
        state.update(cash=0, qty=dict.fromkeys(feed.NAMES, 0), due={"sale": 1})
        values = api.measure(state, {}, feed.laws())
        self.assertEqual(list(values.values()), [Q(0)] * 5)
        state["due"].clear()
        with self.assertRaises(ValueError):
            api.measure(state, {}, feed.laws())
        state["qty"]["I"] = 1
        for marks in ({}, {"I": None}, {"I": 0}, {"I": True}, {"I": 10.5}):
            with self.assertRaises(ValueError):
                api.measure(state, marks, feed.laws())

    def test_current_marks_and_supplied_laws(self):
        state: dict = feed.initial()
        laws = ((-1000,) * 40, (100,) * 40)
        w = Q(64_100, 100_000)
        values = api.measure(state, feed.marks(0), laws)
        self.assertEqual(values["B"], -w / 100)
        self.assertEqual(values["ROBUST"], w / 10)
        with self.assertRaises(ValueError):
            api.measure(state, feed.marks(0), (laws[0], laws[1][:-1]))
        state["due"]["sale"] = 1
        state["paid"].append("sale")
        with self.assertRaises(ValueError):
            api.measure(state, feed.marks(0), laws)

    def test_cli_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            args = [Path(__file__).resolve().parents[5], Path(tmp) / "new"]
            self.assertEqual(run.cli(args), 0)
            path = args[1] / "summary.json"
            text = path.read_bytes()
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli(args), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertEqual(path.read_bytes(), text)
