from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from api import _shares_ok_after, feed, plan, study
from run import HERE, main


def account(cash, positions):
    state = feed.old.initial()
    state["cash"] = cash
    state["qty"] = dict.fromkeys(feed.old.NAMES, 0)
    state["qty"].update(positions)
    return state


class PlannerTests(unittest.TestCase):
    def test_preexisting_issue_crosses_limit_due_to_other_purchases(self):
        state = account(9_000_200_000, {"A": 10})
        prices = feed.old.marks(1)
        order = feed.old.order("M", 7, 10_000)
        inputs = deepcopy((state, prices, order))
        self.assertEqual(plan(state, prices, order, 7), dict(size=2, cash=7, stock=7, issue=2, risk=7))
        self.assertEqual(plan(state, prices, order, 1), dict(size=1, cash=7, stock=7, issue=2, risk=1))
        self.assertEqual((state, prices, order), inputs)
        self.assertTrue(all(_shares_ok_after(state, prices, order, qty) for qty in range(3)))
        self.assertFalse(_shares_ok_after(state, prices, order, 3))

    def test_initial_violation_or_missing_mark_stops_at_zero(self):
        prices = feed.old.marks(1)
        order = feed.old.order("M", 7, 10_000)
        concentrated = account(8_999_999_999, {"A": 10})
        invested = account(19_000_000_000, dict.fromkeys(feed.old.NAMES[:10], 81))
        for state in (concentrated, invested):
            with self.assertRaisesRegex(ValueError, "Исходное нарушение долей"):
                plan(state, prices, order, 0)
        valid = account(9_000_200_000, {"A": 10})
        with self.assertRaises(ValueError):
            plan(valid, {k: v for k, v in prices.items() if k != "A"}, order, 0)
        with self.assertRaises(ValueError):
            plan(valid, {k: v for k, v in prices.items() if k != "M"}, order, 0)
        with self.assertRaises(ValueError):
            plan(valid, prices, order, True)

    def test_declared_cap_and_due_do_not_increase_cash(self):
        state = account(0, {})
        state["due"]["sale_A"] = 20_000_000_000
        prices = feed.old.marks(1)
        order = feed.old.order("M", 7, 10_000)
        self.assertEqual(plan(state, prices, order, 3), dict(size=0, cash=0, stock=7, issue=7, risk=3))

    def test_stock_cut_and_grid(self):
        result = study()
        self.assertEqual(result, dict(
            primary_size=[79, 78, 79, 38], cuts_by_bp=[0, 0, 0, 3],
            max_removed=3, k80_early=[79, 79, 79, 76],
        ))
        state, prices, order = feed.before_m(80, True, 100)
        self.assertEqual(plan(state, prices, order, 79), dict(size=76, cash=79, stock=76, issue=79, risk=79))

    def test_cli_will_not_overwrite(self):
        with tempfile.TemporaryDirectory() as parent:
            out = Path(parent) / "existing"
            out.mkdir()
            result = out / "summary.json"
            result.write_text("unchanged", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "^STOP - "):
                main([str(HERE.parents[4]), str(out)])
            self.assertEqual(result.read_text(encoding="utf-8"), "unchanged")
