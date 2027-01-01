import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r177 import feed
from r177.results.astra import api, run


def above(left, right):
    return left[0] * right[1] > right[0] * left[1]


class TestChoice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = feed.example(*feed.PRIMARY)

    def test_exact_budget_and_ties(self):
        # В 11 сценариях рост новой позиции в точности покрывает комиссию
        bump, remainder = divmod(self.ctx.nav, 200 * (feed.MARK // 10_000))
        self.assertEqual(remainder, 0)
        law = ((0, 10, 10),) * 11 + ((0, 10 + bump, 10 + bump),)
        ctx = replace(self.ctx, H=law, B=law, cash=self.ctx.debit, max_count=1)
        with patch.object(feed, "wealth", wraps=feed.wealth) as wealth:
            r = api.choose(ctx)
            self.assertEqual(wealth.call_count, 2 * r["feasible"])
            self.assertEqual(len({(c.args[1], c.args[2]) for c in wealth.call_args_list}), 6)
        self.assertEqual((r["within"], r["q"]), (3, (0, 0)))
        self.assertTrue(all(r[k] == (0, 1) for k in ("h", "b", "minimax", "fixed")))
        self.assertEqual(200 * r["tops"][0], 201 * ctx.nav**12)
        # На одну миллионную меньше NAV, отношение уже выше допуска
        over = api.choose(replace(ctx, nav=ctx.nav - 1))
        self.assertEqual((over["within"], over["q"]), (2, (0, 1)))

    def test_benchmark_changes_only_external_ratio(self):
        ctx = replace(self.ctx, max_count=3)
        r = api.choose(ctx)
        a, b = r["tops"]
        with patch.object(feed, "wealth", wraps=feed.wealth) as wealth:
            external = api.choose(ctx, (2 * a, 2 * b))
            self.assertEqual(wealth.call_count, 2 * r["feasible"])
        n, d = external["benchmark_ratio"]
        self.assertEqual(n * r["ratio"][1], 2 * d * r["ratio"][0])
        self.assertEqual(external, dict(r, benchmark_ratio=(n, d)))

    def test_empty_zero_and_invalid(self):
        empty = api.choose(replace(self.ctx, max_count=-1))
        self.assertEqual((empty["status"], empty["feasible"], empty["q"]), ("EMPTY", 0, None))
        only_cash = api.choose(replace(self.ctx, cash=0, max_count=0))
        self.assertEqual((only_cash["status"], only_cash["within"], only_cash["q"]),
                         ("PLAN", 1, (0, 0)))
        self.assertEqual(only_cash["ratio"], (1, 1))
        for bad in ((0, 1), (True, 1), (1,), (1, 2.0)):
            with self.assertRaises(ValueError):
                api.choose(self.ctx, bad)
        with self.assertRaises(ValueError):
            api.choose(replace(self.ctx, H=None))

    def test_grid(self):
        rows = list(api._comparisons())
        self.assertEqual(len(rows), 16)
        with patch.object(api, "_comparisons", return_value=iter(rows)):
            summary = api.study()
        primary = summary.pop("primary")
        if not isinstance(primary, dict):
            self.fail("Нет ответа для основного примера")
        self.assertEqual(summary, dict(conflicts=13, no_trade_plans=8, control_over_budget=26,
                                      worse_relative=0, worse_common=0))
        self.assertEqual((primary["feasible"], primary["within"]), (25640, 1583))
        self.assertEqual(primary["q"], (160, 66))
        self.assertEqual(feed.split(self.ctx, primary["q"]), (80, 80, 33, 33))
        self.assertEqual(primary["minimax"], (160, 144))
        self.assertEqual(primary["ratio"], (1, 1))
        # Сверяем максимумы и границу по полным сценарным стоимостям
        for model, top in zip(("H", "B"), primary["tops"], strict=True):
            self.assertEqual(top, prod(feed.wealth(self.ctx, primary["minimax"], model)))
            self.assertLessEqual(200 * top, 201 * prod(feed.wealth(self.ctx, primary["q"], model)))
        for x in range(66, 161):
            # Для 225 акций не хватает допуска хотя бы одного прогноза
            self.assertTrue(any(
                200 * top > 201 * prod(feed.wealth(self.ctx, (x, 225 - x), law))
                for law, top in zip(("H", "B"), primary["tops"], strict=True)
            ))

        repaired = 0
        for _, wide, narrow in rows:
            self.assertFalse(above(wide["ratio"], narrow["ratio"]))
            self.assertFalse(above(wide["ratio"], narrow["benchmark_ratio"]))
            for r in (wide, narrow):
                self.assertFalse(above(r["ratio"], r["fixed_ratio"]))
                self.assertFalse(above(r["fixed_ratio"], r["control_ratio"]))
                self.assertEqual(r["status"] == "CONFLICT", r["q"] is None)
                self.assertEqual(r["within"] == 0, above(r["ratio"], (201, 200)))
                if above(r["control_ratio"], (201, 200)) and not above(r["fixed_ratio"], (201, 200)):
                    repaired += 1
        self.assertEqual(repaired, 1)

    def test_safe_cli(self):
        with TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], tmp]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(Path(tmp).iterdir()))
