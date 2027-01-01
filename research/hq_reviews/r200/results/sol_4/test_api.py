from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r200 import feed
from r200.results.sol_4 import api


class PrefixOnly(dict):
    def __init__(self, value, forbidden):
        super().__init__(value)
        self.forbidden = forbidden

    def __getitem__(self, key):
        if key in self.forbidden:
            raise AssertionError("Открыт более поздний этап")
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key in self.forbidden:
            raise AssertionError("Открыт более поздний этап")
        return super().get(key, default)


def _orders(panel):
    return {row["name"]: row for row in panel["facts"]["orders"]}


class ExecutionPanelTest(unittest.TestCase):
    def test_only_prefix_before_the_buy_reply(self):
        plan = feed.sample("B", None, "plan")
        view = feed.frame(plan)
        result = api.panel(
            PrefixOnly(plan | {"decision_id": "TEST-RESTART"}, {"sales", "buys", "close"}),
            PrefixOnly(view, {"cost", "protection"}),
        )
        self.assertIsNone(result["facts"]["actual"])
        self.assertEqual(result["facts"]["limit_case"]["fee"], 231_456)
        self.assertNotIn("TEST-RESTART", str(result))
        self.assertTrue(all(row["reply_qty"] is None for row in _orders(result).values()))

        sold = feed.sample("B", "full", "sales")
        view = feed.frame(sold)
        with patch.object(feed, "frame", side_effect=AssertionError("Представление уже передано")):
            result = api.panel(PrefixOnly(sold, {"buys", "close"}), PrefixOnly(view, {"cost"}))
        self.assertEqual(result["facts"]["actual"]["slippage_bp"], "10")
        self.assertEqual(result["facts"]["actual"]["fee_bp"], "2997/1000")
        self.assertEqual(result["facts"]["limit_case"]["slippage"], 390_000)
        row = _orders(result)["TEST_E"]
        self.assertEqual((row["admitted"], row["protected_offer"], row["reply_qty"]), (9, 8, None))

    def test_approval_cut_refusal_and_ambiguous_buy_shortfall(self):
        state = feed.sample("B", "half", "sales")
        result = api.panel(state, feed.frame(state))
        orders = _orders(result)
        self.assertEqual(result["facts"]["protection_status"], "STOP")
        self.assertEqual(result["facts"]["actual"]["fee"], 2_997)
        self.assertEqual(orders["TEST_B"]["reply_qty"], 0)
        self.assertEqual(orders["TEST_B"]["unreceived_bounds"], [1, 1])
        self.assertIsNone(orders["TEST_B"]["execution"])
        self.assertEqual(orders["TEST_E"]["removed_before_queue"], 9)
        self.assertIsNone(orders["TEST_E"]["reply_qty"])

        state = feed.sample("B", "guard", "buys")
        result = api.panel(PrefixOnly(state, {"close"}), PrefixOnly(feed.frame(state), {"cost"}))
        row = _orders(result)["TEST_G"]
        self.assertEqual((row["admitted"], row["protected_offer"], row["reply_qty"]), (2, 1, 1))
        self.assertEqual(row["removed_before_queue"], 0)
        self.assertEqual(row["unreceived_bounds"], [0, 1])
        self.assertEqual(row["execution"]["slippage_bp"], "1600/199")
        self.assertEqual(row["execution"]["fee"], 14_937)
        self.assertIsNone(result["facts"]["limit_case"])

    def test_no_fills_and_cost_decomposition_of_three_pairs(self):
        result = api.study()
        self.assertEqual(len(result["cases"]), 36)
        none = result["cases"]["B/none/close"]["facts"]["actual"]
        self.assertEqual((none["turnover"], none["fee"], none["slippage"]), (0, 0, 0))
        self.assertIsNone(none["slippage_bp"])

        b = result["comparison"]["B"]
        self.assertEqual(b["nav_delta"], 1_720_715)
        self.assertEqual(b["effects"], {"fee_saving": 20_715, "slippage_saving": 50_000, "movement": 1_650_000})
        self.assertEqual(sum(Fraction(s) for s in b["effect_shares"].values()), 1)
        self.assertEqual(b["removed"]["TEST_C"]["movement"], -50_000)
        self.assertEqual(result["comparison"]["H"]["effects"], b["effects"])
        self.assertEqual(result["comparison"]["M"]["effect_share_reason"], "ZERO_NAV_DELTA")
        self.assertIsNone(result["comparison"]["M"]["effect_shares"]["movement"])
