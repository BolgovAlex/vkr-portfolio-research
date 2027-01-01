from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import bridge, render


SIGNAL = "2020-04-30"
EXECUTION = "2020-05-01"
END = "2020-05-29"
M = 10_000_000


def ticket(*, held, target, sent, q, price, fee, mark):
    limit = (price or M) if sent else None
    return (
        dict(held=held, target=target, sent=sent, m=M, limit=limit),
        dict(q=q, price=price, fee=fee),
        mark,
    )


def case(positions, start=100_000_000):
    fills = {k: fill for k, (p, fill, _) in positions.items() if p["sent"]}
    fee = sum(r["fee"] for r in fills.values())
    first_nav = start + 300_000 - fee
    final = first_nav + 700_000
    return {
        "book": "B", "signal": SIGNAL, "execution": EXECUTION, "end": END, "phase": "MODEL",
        "start": start, "reserve": 0, "slack": 0, "final": final,
        "positions": {k: p for k, (p, _, _) in positions.items()},
        "fills": fills, "marks": {k: v for k, (_, _, v) in positions.items()},
        "days": [
            dict(date=EXECUTION, phase="MODEL", nav=first_nav, price_change=300_000, earned=0, fee=fee),
            dict(date=END, phase="MODEL", nav=final, price_change=200_000, earned=500_000, fee=0),
        ],
    }


class BridgeTests(unittest.TestCase):
    def test_exact_nav_and_reference_reconcile_through_two_sources_of_shortfall(self):
        c = case({"X": ticket(held=10, target=16, sent=4, q=3, price=10_100_000, fee=9_090, mark=12_000_000)})
        r = bridge(c)
        self.assertEqual((r["price_change"], r["earned"], r["fees"]), (500_000, 500_000, 9_090))
        self.assertEqual((r["change"], r["execution"]), (990_910, 309_090))
        self.assertEqual((r["cut"]["exact"], r["rejected"]["exact"]), (4_000_000, 2_000_000))
        self.assertEqual((r["loss"]["exact"], r["reference"]["exact"]), (6_309_090, 107_300_000))
        self.assertEqual(Fraction(r["loss_bp"]), Fraction(630_909, 1000))
        self.assertEqual((r["change_sign"], r["relative_sign"], r["sign_difference"]), ("POS", "NEG", "YES"))
        self.assertEqual(r["strict_opposition"], "YES")

    def test_sell_refusal_keeps_unknown_mark_and_known_cash_ledger(self):
        c = case({"X": ticket(held=5, target=0, sent=-4, q=0, price=None, fee=0, mark=None)})
        r = bridge(c)
        self.assertEqual(r["execution"], 0)
        self.assertEqual(r["loss"], {
            "constant": 50_000_000, "coeff": {f"{END}/X": -5}, "exact": None, "sign": "UNKNOWN",
        })
        self.assertEqual(r["reference"]["constant"], r["final"] + 50_000_000)
        self.assertEqual(r["reference"]["coeff"], r["loss"]["coeff"])
        self.assertIsNone(r["loss_bp"])
        result = {"cases": {f"B/{SIGNAL}": r}}
        report = render(result, "B", SIGNAL)
        self.assertIn(f"151 USD - 5 × v[{END}/X]", report)
        self.assertIn("ставка UNKNOWN", report)
        self.assertEqual(render(result, "H", SIGNAL), "UNKNOWN")

    def test_possible_zero_is_not_a_proven_strict_opposition(self):
        c = case({
            "X": ticket(held=0, target=1, sent=1, q=0, price=None, fee=0, mark=None),
            "Y": ticket(held=0, target=1, sent=0, q=0, price=None, fee=0, mark=20_000_000),
        })
        r = bridge(c)
        self.assertEqual(r["loss"]["constant"], 0)
        self.assertEqual(r["loss"]["coeff"], {f"{END}/X": 1})
        self.assertEqual(r["relative_sign"], "UNKNOWN")
        self.assertEqual(r["sign_difference"], "YES")
        self.assertEqual(r["strict_opposition"], "UNKNOWN")

    def test_fully_filled_row_has_no_coefficient_even_without_mark(self):
        c = case({"X": ticket(held=5, target=2, sent=-3, q=-3, price=M, fee=9_000, mark=None)}, start=0)
        r = bridge(c)
        self.assertEqual((r["loss"]["exact"], r["loss"]["coeff"]), (9_000, {}))
        self.assertIsNone(r["execution_bp"])
        self.assertIsNone(r["change_bp"])
        self.assertIsNone(r["loss_bp"])

    def test_wrong_ledger_balance_or_fee_stops(self):
        c = case({"X": ticket(held=0, target=1, sent=1, q=1, price=M, fee=3_000, mark=M)})
        c["days"][0]["nav"] += 1
        with self.assertRaisesRegex(ValueError, "STOP баланс"):
            bridge(c)
        c["days"][0]["nav"] -= 1
        c["fills"]["X"]["fee"] += 1
        with self.assertRaisesRegex(ValueError, "STOP цена или комиссия"):
            bridge(c)


if __name__ == "__main__":
    unittest.main()
