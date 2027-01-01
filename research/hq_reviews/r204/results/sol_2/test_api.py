from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import bridge, render


def case(credited=True):
    buy = {"q": 1, "price": 10010, "fee": 30030, "net": -100130030}
    sell = {"q": -2, "price": 7990, "fee": 47940, "net": 159752060}
    claims_end = {"sale-Y": 159752060, "div-X": 500000, "div-Y": 500000}
    if not credited:
        claims_end["old"] = 20000000
    return {
        "id": "B/example", "model": "B", "queue": "guard", "protected": True, "gate": "FULL",
        "step": 72, "next_step": 73,
        "start": 1620000000, "cash": 1000000000, "claims": {"old": 20000000},
        "orders": {
            "X": {"h": 2, "t": 8, "n": 6, "s": 5, "m": 10000, "limit": 10010},
            "Y": {"h": 5, "t": 2, "n": -3, "s": -3, "m": 8000, "limit": 7990},
        },
        "approved": {"X": {"g": 4, "a": 2}, "Y": {"g": -3, "a": -3}},
        "sales": {"Y": sell}, "fills": {"X": buy, "Y": sell},
        "marks": {"X": 11000, "Y": 9000}, "dividends": {"X": 250000, "Y": 100000},
        "credits": {"old": credited}, "claims_end": claims_end,
        "cash_end": 919869970 if credited else 899869970,
        "positions": {"X": 3, "Y": 3}, "nav": 1680622030, "breach10": False, "breach80": False,
    }


class BridgeTests(unittest.TestCase):
    def test_exact_bridge_and_dividends_on_starting_lots(self):
        r = bridge(case())
        self.assertEqual((r["nav"], r["reference"], r["total"]), (1680622030, 1721000000, 40377970))
        self.assertEqual((r["execution"], r["initial"], r["gate_effect"]), (377970, 10000000, 10000000))
        self.assertEqual((r["protection"], r["response"]), (20000000, 0))
        self.assertEqual((r["securities"]["X"]["response"], r["securities"]["Y"]["response"]), (10000000, -10000000))
        self.assertEqual(r["earned"], 1000000)
        self.assertEqual(r["securities"]["Y"]["earned"], 500000)
        self.assertEqual(r["strict_opposition"], "YES")
        self.assertEqual(Fraction(r["bp"]["total"]), Fraction(4037797, 16200))
        self.assertIn("X 6 / 5 / 4 / 2 / 1", render(r))

    def test_credit_confirmation_transfers_previous_claim_not_income(self):
        yes, no = bridge(case()), bridge(case(False))
        self.assertEqual((yes["credited"], no["credited"]), (20000000, 0))
        self.assertEqual(yes["cash_end"] - no["cash_end"], 20000000)
        self.assertEqual(no["claims_end"] - yes["claims_end"], 20000000)
        for key in ("nav", "reference", "earned", "cash_after_purchases"):
            self.assertEqual(yes[key], no[key])

    def test_future_confirmation_cannot_cover_purchase(self):
        c = case()
        c["cash"] = 100130029
        c["start"] = 720130029
        with self.assertRaisesRegex(ValueError, "STOP доступная касса"):
            bridge(c)

    def test_missing_approval_preserves_combined_loss(self):
        c = case()
        del c["approved"]["X"]["a"]
        r = bridge(c)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["total"], 40377970)
        self.assertEqual(r["after_gate"], 20000000)
        self.assertIsNone(r["protection"])
        self.assertIsNone(r["response"])
        self.assertTrue(r["reference_verified"])
        report = render(r)
        self.assertIn("X 6 / 5 / 4 / UNKNOWN / 1", report)
        self.assertIn("Защита и ответ вместе 20 USD", report)

    def test_missing_mark_preserves_execution_and_cash(self):
        c = case()
        del c["marks"]["X"]
        r = bridge(c)
        self.assertEqual((r["nav"], r["execution"], r["cash_end"]), (1680622030, 377970, 919869970))
        self.assertIsNone(r["reference"])
        self.assertIsNone(r["total"])
        self.assertFalse(r["reference_verified"])
        self.assertEqual(r["status"], "UNKNOWN")

    def test_blocked_purchase_is_gate_effect_and_has_no_response_cost(self):
        c = {
            "id": "B/example", "model": "B", "queue": "close", "protected": False, "gate": "BREACH",
            "step": 72, "next_step": 73,
            "start": 1000000000, "cash": 900000000, "claims": {},
            "orders": {"X": {"h": 1, "t": 2, "n": 1, "s": 1, "m": 10000, "limit": 10010}},
            "approved": {"X": {"g": 0, "a": 0}}, "sales": {},
            "fills": {"X": {"q": 0, "price": None, "fee": 0, "net": 0}},
            "marks": {"X": 11000}, "dividends": {}, "credits": {}, "claims_end": {},
            "cash_end": 900000000, "positions": {"X": 1}, "nav": 1010000000,
            "breach10": True, "breach80": False,
        }
        r = bridge(c)
        self.assertEqual((r["gate_effect"], r["protection"], r["response"]), (10000000, 0, 0))
        self.assertEqual((r["reference"], r["total"]), (1020000000, 10000000))
        self.assertEqual(r["stages"]["a"]["buy_shares"], 0)


if __name__ == "__main__":
    unittest.main()
