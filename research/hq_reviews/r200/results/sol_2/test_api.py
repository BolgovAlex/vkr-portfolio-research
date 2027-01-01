import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import panel
from r200 import feed


USD = feed.USD


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        state = feed.sample("B", "full", "sales")
        cls.full_sales = (state, feed.frame(state))

    def test_sales_uses_only_current_view_and_full_protected_list(self):
        state, view = self.full_sales
        before = deepcopy((state, view))
        with patch.object(feed, "frame", side_effect=AssertionError("повторная сборка")):
            answer = panel(state, view)
        facts = answer["facts"]
        self.assertEqual((state, view), before)
        self.assertEqual(answer["status"], "PASS")
        self.assertEqual(facts["original_reserve"], 651_835_492)
        self.assertEqual(facts["protected_reserve"], 582_764_777)
        self.assertEqual(facts["free_after_reserve"], 187_235_223)
        self.assertEqual(len(facts["pending"]), 7)
        self.assertEqual(sum(row["quantity"] for row in facts["pending"]), 71)
        self.assertEqual({row[0] for row in answer["rows"]}, set(view["protection"]["initial"]))
        self.assertNotIn("buys", state)
        self.assertNotIn("close", state)

    def test_stop_has_visible_cash_and_no_pending_confirmation(self):
        state = feed.sample("B", "half", "sales")
        view = feed.frame(state)
        result = panel(state, view)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["facts"]["cash"], 770 * USD)
        self.assertEqual(result["facts"]["pending"], [])
        self.assertIsNone(result["facts"]["next_action"])
        self.assertIn("даже при пустой очереди", result["summary"])
        self.assertEqual({row[0] for row in result["rows"]}, {"TEST_A", "TEST_B"})

    def test_removed_order_is_visible_and_is_not_pending(self):
        state, view = deepcopy(self.full_sales)
        p = view["protection"]
        ticket = p["ticket"]
        quantity, limit = ticket["orders"].pop("TEST_C")
        ticket["reply"]["data"]["TEST_C"] = [0, None]
        p["buys"].pop("TEST_C")
        reserve = quantity * limit * (feed.CENT + feed.FEE_BP)
        p["reserve"] -= reserve
        p["free"] += reserve
        result = panel(state, view)
        self.assertNotIn("TEST_C", {row["name"] for row in result["facts"]["pending"]})
        row = next(r for r in result["rows"] if r[0] == "TEST_C")
        self.assertEqual(row[-2:], ["3,00 USD", "Снята"])
        self.assertEqual(row[3], "0")

    def test_new_plan_and_conflicting_later_stage(self):
        state = {
            "model": "M", "decision_id": "TEST-RESTART",
            "choices": {"M": {"ticket": {"sells": {"TEST_Z": [-1, 200]}}}},
        }
        account = {"step": 91, "cash": 10 * USD, "nav": 16 * USD, "claims_total": 0,
                   "equity": 6 * USD, "holdings": {"TEST_Z": 3}}
        view = {"model": "M", "phase": "plan", "account": account}
        result = panel(state, view)
        self.assertEqual(result["facts"]["step"], 91)
        self.assertEqual(result["rows"], [["TEST_Z", "Продажа", "1", "2,00 USD"]])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            panel({**state, "close": object()}, view)

    def test_after_buys_asks_for_close_inputs_without_using_protection_as_spending(self):
        state = {
            "model": "H",
            "book": {"step": 80, "claims": {"79/S/TEST_A": 2 * USD}, "old": {"TEST_A": 1},
                     "history": [{"marks": {"TEST_A": 1000, "TEST_B": 1000}}]},
            "sales": {},
            "buys": {"buys": {"TEST_B": {"net": -10_003_000}}},
        }
        account = {"step": 80, "cash": 19_997_000, "nav": 41_997_000, "claims_total": 2 * USD,
                   "equity": 20 * USD, "holdings": {"TEST_A": 1, "TEST_B": 1}}
        view = {"model": "H", "phase": "buys", "account": account, "protection": {"status": "STOP"}}
        result = panel(state, view)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["facts"]["spent"], 10_003_000)
        self.assertEqual(result["facts"]["next_action"], "close")
        self.assertEqual(result["facts"]["close_inputs"]["marks"], ["TEST_A", "TEST_B"])
        self.assertNotIn("close", state)

    def test_closed_account_transfers_exact_holdings_to_next_plan(self):
        state = {
            "model": "M", "sales": {}, "buys": {"buys": {}},
            "close": {"result": {
                "book": {"step": 91, "cash": 10 * USD, "old": {"TEST_Z": 3},
                         "claims": {"90/D/TEST_Z": 2 * USD}},
                "nav": 18 * USD, "residual": 0,
            }},
        }
        account = {"step": 90, "next_step": 91, "nav": 18 * USD, "cash": 10 * USD,
                   "claims_total": 2 * USD, "equity": 6 * USD, "holdings": {"TEST_Z": 3},
                   "marks": {"TEST_Z": 200}}
        view = {"model": "M", "phase": "close", "account": account}
        result = panel(state, view)
        self.assertEqual(result["facts"]["next_action"], "plan")
        self.assertEqual(result["facts"]["next_step"], 91)
        self.assertEqual(result["rows"], [["TEST_Z", "3", "2,00 USD"]])
        state["close"]["result"]["book"]["old"] = {"TEST_Z": 2}
        with self.assertRaisesRegex(ValueError, "^STOP"):
            panel(state, view)


if __name__ == "__main__":
    unittest.main()
