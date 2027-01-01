from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import render, report, ticket
from r205 import feed


SIGNAL = "2020-06-11"
ID = f"H/{SIGNAL}"


def plan(orders):
    reserve = sum(max(o["sent"], 0) * o["limit"] * 10003 for o in orders.values())
    return {
        "id": ID, "book": "H", "signal": SIGNAL, "orders": orders,
        "start": 1_000_000_000, "reserve": reserve, "slack": 1_000_000,
    }


def reply(fills):
    return {"id": ID, "execution": "2020-06-12", "fills": fills}


class TicketTests(unittest.TestCase):
    def test_exact_fee_inclusive_boundary_uses_signal_only(self):
        p = plan({"X": {"sent": 3, "m": 10003, "limit": 11000}})
        with patch.object(feed, "replies", side_effect=AssertionError):
            t = ticket(p, 100)
        self.assertEqual(t["orders"]["X"]["bound"], 10100)
        self.assertEqual(t["orders"]["X"]["bound_rate_bp"], "100")
        self.assertEqual(t["reserve"], 303090900)
        self.assertEqual(t["released"], 27008100)
        self.assertNotIn("execution", t)
        self.assertNotIn("price", t["orders"]["X"])
        self.assertIn("Предел 101 USD, READY", render(t, "X"))

    def test_exact_threshold_and_one_cent_beyond(self):
        p = plan({
            "X": {"sent": 3, "m": 10003, "limit": 11000},
            "Y": {"sent": 3, "m": 10003, "limit": 11000},
        })
        r = report(p, reply({
            "X": {"q": 1, "price": 10100, "fee": 30300},
            "Y": {"q": 2, "price": 10101, "fee": 60606},
        }), 100)
        self.assertEqual(r["phase"], "PLAN_CLOSE_3")
        self.assertEqual((r["weight"], r["compatible"], r["share"]), (300090000, 100030000, "1/3"))
        self.assertEqual((r["orders"]["X"]["cost"], r["orders"]["X"]["status"]), (1000300, "WITHIN"))
        self.assertEqual(r["orders"]["Y"]["status"], "OUTSIDE")
        self.assertGreater(Fraction(r["orders"]["Y"]["rate_bp"]), 100)
        self.assertEqual(r["signed_cost"], 3020906)

    def test_favorable_sale_and_refusal_in_same_package(self):
        p = plan({
            "X": {"sent": -4, "m": 10000, "limit": 9900},
            "Y": {"sent": 1, "m": 10000, "limit": 10500},
        })
        r = report(p, reply({
            "X": {"q": -2, "price": 10200, "fee": 61200},
            "Y": {"q": 0, "price": None, "fee": 0},
        }), 100)
        self.assertEqual((r["signed_cost"], r["weight"], r["compatible"]), (-3938800, 200000000, 200000000))
        self.assertEqual((r["status"], r["rejected"]), ("WITHIN", 1))
        self.assertEqual(r["orders"]["Y"]["status"], "REJECTED")
        self.assertIsNone(r["orders"]["Y"]["rate_bp"])
        self.assertIn("ставка -196,94 б.п.", render(r, "X"))
        self.assertIn("REJECTED, подтвержден нулевой ответ", render(r, "Y"))
        self.assertEqual(render(r, "Z"), "UNKNOWN")

    def test_blocked_tick_does_not_change_frozen_fill_and_zero_weight_is_unknown(self):
        p = plan({"X": {"sent": 1, "m": 1, "limit": 1}})
        actual = report(p, reply({"X": {"q": 1, "price": 1, "fee": 3}}), 0)
        self.assertIsNone(actual["orders"]["X"]["bound"])
        self.assertEqual((actual["reserve"], actual["orders"]["X"]["status"]), (0, "OUTSIDE"))
        rejected = report(p, reply({"X": {"q": 0, "price": None, "fee": 0}}), 0)
        self.assertEqual((rejected["orders"]["X"]["status"], rejected["status"]), ("REJECTED", "UNKNOWN"))
        self.assertIsNone(rejected["share"])

    def test_missing_answer_and_malformed_chronology_stop(self):
        p = plan({"X": {"sent": 1, "m": 10000, "limit": 10500}})
        with self.assertRaisesRegex(ValueError, "STOP состав ответа"):
            report(p, reply({}), 100)
        r = reply({"X": {"q": 1, "price": 10100, "fee": 30300}})
        with self.assertRaisesRegex(ValueError, "STOP порядок"):
            report(p, dict(r, execution=SIGNAL), 100)
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            report(p, reply({"X": {"q": 1, "price": None, "fee": 30300}}), 100)


if __name__ == "__main__":
    unittest.main()
