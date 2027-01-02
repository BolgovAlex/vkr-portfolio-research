from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import trial


def example(credited=True):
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
        "positions": {"X": 3, "Y": 3}, "nav": 1680622030, "breach10": True, "breach80": False,
    }


class TrialTests(unittest.TestCase):
    def test_partial_chain_and_account_reconcile(self):
        r = trial(example())
        x, y = (r["assets"][k] for k in ("X", "Y"))
        self.assertEqual([x[k] for k in ("n", "s", "g", "a", "q", "l")], [6, 5, 4, 2, 1, 3])
        self.assertEqual((x["protection_cut"], x["unfilled"], x["response"]), (2, 1, "PARTIAL"))
        self.assertEqual((y["q"], y["l"], y["response"]), (-2, 3, "PARTIAL"))
        self.assertEqual((r["movement"], r["gap"], r["fee"], r["earned"]), (60000000, 300000, 77970, 1000000))
        self.assertEqual((r["nav"], r["change"]), (1680622030, 60622030))
        self.assertEqual((r["cash_end"], r["rights_end"]), (919869970, 160752060))
        self.assertEqual((r["breach10"], r["breach80"]), (True, False))

    def test_credit_after_buys_changes_cash_and_rights_not_income(self):
        before, after = trial(example(False)), trial(example(True))
        self.assertEqual(before["after_buys"], after["after_buys"])
        self.assertEqual(after["cash_end"] - before["cash_end"], 20000000)
        self.assertEqual(before["rights_end"] - after["rights_end"], 20000000)
        self.assertEqual(before["nav"], after["nav"])
        self.assertEqual(before["earned"], after["earned"])
        c = example()
        c["cash"] = 100130029
        c["start"] = 720130029
        with self.assertRaisesRegex(ValueError, "STOP касса до зачисления"):
            trial(c)

    def test_disallowed_buy_is_not_a_zero_fill_of_an_open_order(self):
        c = {
            "id": "B/example", "model": "B", "queue": "no-buy", "protected": False, "gate": "BREACH",
            "step": 72, "next_step": 73, "start": 1000000000, "cash": 900000000, "claims": {},
            "orders": {"X": {"h": 1, "t": 2, "n": 1, "s": 1, "m": 10000, "limit": 10010}},
            "approved": {"X": {"g": 0, "a": 0}}, "sales": {},
            "fills": {"X": {"q": 0, "price": None, "fee": 0, "net": 0}},
            "marks": {"X": 11000}, "dividends": {}, "credits": {}, "claims_end": {},
            "cash_end": 900000000, "positions": {"X": 1}, "nav": 1010000000, "breach10": True, "breach80": False,
        }
        no_order = trial(c)["assets"]["X"]
        self.assertEqual((no_order["gate_cut"], no_order["unfilled"], no_order["response"]), (1, 0, "NO_ORDER"))
        c["approved"]["X"] = {"g": 1, "a": 1}
        c["gate"] = "FULL"
        rejected = trial(c)["assets"]["X"]
        self.assertEqual((rejected["gate_cut"], rejected["unfilled"], rejected["response"]), (0, 1, "ZERO"))
        self.assertIsNone(rejected["price"])

    def test_exact_risk_limits_are_not_exceeded(self):
        ids = [f"X{k}" for k in range(8)]
        c = {
            "id": "M/equality", "model": "M", "queue": "flat", "gate": "FULL", "protected": False,
            "step": 72, "next_step": 73, "start": 1000000000, "cash": 200000000, "claims": {},
            "orders": {k: dict(h=1, t=1, n=0, s=0, m=10000, limit=None) for k in ids},
            "approved": {k: dict(g=0, a=0) for k in ids}, "sales": {},
            "fills": {k: dict(q=0, price=None, fee=0, net=0) for k in ids},
            "marks": dict.fromkeys(ids, 10000), "dividends": {}, "credits": {}, "claims_end": {},
            "cash_end": 200000000, "positions": dict.fromkeys(ids, 1), "nav": 1000000000,
            "breach10": False, "breach80": False,
        }
        r = trial(c)
        self.assertEqual((r["max_issue_bp"], r["equity_bp"]), ("1000", "8000"))
        self.assertTrue(r["risk_verified"])
        c["breach80"] = True
        with self.assertRaisesRegex(ValueError, "STOP лимиты"):
            trial(c)

    def test_missing_mark_keeps_confirmed_cash_but_prevents_inference(self):
        c = example()
        del c["marks"]["X"]
        r = trial(c)
        self.assertEqual((r["nav"], r["cash_end"], r["status"]), (1680622030, 919869970, "UNKNOWN"))
        self.assertIsNone(r["movement"])
        self.assertIsNone(r["max_issue_bp"])


if __name__ == "__main__":
    unittest.main()
