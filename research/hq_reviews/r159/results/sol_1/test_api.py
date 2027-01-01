from math import expm1, fsum
import unittest

from api import feed, timing
from run import public_result


def signal(size, alpha, binding="B", exit_value=0.04):
    c = (size, 0.0) if size else ()
    z = (0.0, size) if size else ()
    ratios = {"H": (0.0,), "B": (0.0,)}
    if size:
        ratios[binding] = (expm1(-feed.DELTA) / (1 - alpha),)
    return dict(c=c, y=c, z=z, e=exit_value, t=feed.RATE, P=size, N=size,
                lambdas={"joint": alpha}, ratios=ratios)


def unequal_rows():
    first = signal(0.04, 0.25, "B")
    second = signal(0.08, 0.75, "H")
    mandatory = signal(0, 0, exit_value=0.2)
    return feed.planned((first, second) + (mandatory,) * 268)


class TimingTests(unittest.TestCase):
    def test_weighted_budget_and_forecast_direction(self):
        rows = unequal_rows()
        self.assertAlmostEqual(rows[0]["lambdas"]["fixed"], 7 / 12)
        self.assertNotEqual(rows[0]["lambdas"]["fixed"], (0.25 + 0.75) / 2)
        self.assertEqual([row["lambdas"]["past"] for row in rows[:2]], [0.5, 0.25])
        for field in ("turnover", "buys", "sales", "fee"):
            differences = [
                getattr(feed.execution(row, "joint"), field)
                - getattr(feed.execution(row, "fixed"), field) for row in rows
            ]
            self.assertAlmostEqual(fsum(differences), 0)

        result = timing(rows)
        self.assertEqual(result["active"], 2)
        self.assertEqual(result["more"], {"fixed": 1, "past": 1})
        self.assertEqual(result["less"], {"fixed": 1, "past": 1})
        self.assertEqual(result["violations"], {"joint": 0, "fixed": 1, "past": 1})
        self.assertEqual(result["past_effect"]["6"]["n"], 270)
        self.assertAlmostEqual(result["past_effect"]["6"]["mean"], 0.06 / 270)
        self.assertTrue(all(v is None for v in public_result(rows, result)["past_effect"].values()))

    def test_no_variable_trade_preserves_obligatory_exit(self):
        rows = feed.planned((signal(0, 0, exit_value=0.2),) * 270)
        result = timing(rows)
        self.assertEqual(result["active"], 0)
        self.assertEqual(result["more"], {"fixed": 0, "past": 0})
        self.assertEqual(result["less"], {"fixed": 0, "past": 0})
        for name in feed.RULES:
            order = feed.execution(rows[0], name)
            self.assertEqual((order.buys, order.sales, order.turnover), (0, 0.2, 0.2))
            self.assertAlmostEqual(order.fee, 0.0002)
        self.assertEqual(result["past_effect"]["6"]["support"], (0, 0, 0))

    def test_past_cannot_include_current_signal(self):
        rows = unequal_rows()
        changed = dict(rows[0], lambdas=dict(rows[0]["lambdas"], past=0.25))
        with self.assertRaisesRegex(ValueError, "хронология"):
            timing((changed, *rows[1:]))

    def test_fee_can_bind_issue_limit_even_at_ten_percent_before_fee(self):
        original, = feed.planned((signal(0, 0, exit_value=0.1),))
        invalid = dict(original, c=(0.0,), y=(0.1,), z=(0.1,),
                       weights=dict.fromkeys(feed.RULES, (0.1,)), turn=dict.fromkeys(feed.RULES, 0.2))
        self.assertEqual(feed.execution(invalid, "joint").largest, 0.1)
        with self.assertRaisesRegex(ValueError, "лимиты"):
            timing((invalid,))

    def test_open_result_protects_recoverable_fixed_past_contrast(self):
        rows = []
        for i in range(270):
            past = 0.2
            fixed = past + (0.03 if i < 2 else -0.03 if i < 4 else 0)
            joint = 0.3 if i % 2 else 0.1
            rows.append({"turn": {"joint": joint, "fixed": fixed, "past": past}})
        values = [row["turn"]["joint"] - row["turn"]["past"] for row in rows]
        effects = {str(b): feed.interval(values, b) for b in feed.BLOCKS}
        self.assertTrue(all(min(v["support"]) >= 5 for v in effects.values()))
        self.assertTrue(all(v is None for v in public_result(rows, {"past_effect": effects})["past_effect"].values()))
