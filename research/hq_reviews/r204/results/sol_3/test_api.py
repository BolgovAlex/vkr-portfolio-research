from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r204 import feed
from r204.results.sol_3.api import cash, study


def half_buy():
    return next(c for c in feed.cases() if c["id"] == "B/guard_half")


class CashTests(unittest.TestCase):
    def test_cash_rights_and_value_from_archived_partial_answer(self):
        c = half_buy()
        original = deepcopy(c)
        r = cash(c)
        self.assertEqual(c, original)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual((r["step"], r["next_step"]), (72, 73))
        self.assertEqual(r["cash_start"], 770_000_000)
        self.assertEqual(r["buy_debit"], 244_853_434)
        self.assertEqual(r["cash_before_credits"], 525_146_566)
        self.assertEqual(r["sale_net"], 119_844_036)
        self.assertEqual(r["earned_by_name"], {"TEST_A": 275_000, "TEST_B": 0})
        self.assertEqual(r["credited_claims"], {"71/D/TEST_B": 20_000_000})
        self.assertEqual(r["cash_end"], 545_146_566)
        self.assertEqual(r["claims_end"], {
            "72/D/TEST_A": 275_000, "72/S/TEST_A": 19_974_006, "72/S/TEST_B": 99_870_030,
        })
        self.assertEqual(r["nav"], 1_000_665_602)
        self.assertEqual(r["premature"]["before_buys_confirmed_and_new"], 140_119_036)
        self.assertEqual(r["premature"]["after_close_counting_claims"], 120_119_036)

    def test_unpaid_opening_claim_stays_out_of_cash(self):
        c = half_buy()
        old_id = "71/D/TEST_B"
        unpaid = c["claims"][old_id]
        c["credits"][old_id] = False
        c["cash_end"] -= unpaid
        c["claims_end"][old_id] = unpaid
        r = cash(c)
        self.assertEqual(r["credited"], 0)
        self.assertEqual(r["cash_end"], r["cash_before_credits"])
        self.assertEqual(r["cash_end"], 525_146_566)
        self.assertEqual(r["claims_end"][old_id], unpaid)
        self.assertEqual(r["premature"]["after_close_counting_claims"], 140_119_036)
        self.assertEqual(r["premature"]["before_buys_confirmed_and_new"], 120_119_036)
        self.assertEqual(r["nav"], c["nav"])

    def test_one_micro_short_cannot_spend_later_credits(self):
        c = half_buy()
        r = cash(c)
        reduction = c["cash"] - r["buy_debit"] + 1
        for key in ("cash", "cash_end", "start", "nav"):
            c[key] -= reduction
        self.assertGreater(c["cash_end"], 0)
        with self.assertRaisesRegex(ValueError, "STOP покупки превышают доступную кассу"):
            cash(c)

    def test_unknown_payment_or_price_preserves_determined_amounts(self):
        c = half_buy()
        c["credits"]["71/D/TEST_B"] = None
        r = cash(c)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["cash_before_credits"], 525_146_566)
        self.assertEqual(r["earned"], 275_000)
        self.assertIsNone(r["credited"])
        self.assertIsNone(r["claims_end"])
        self.assertIsNone(r["cash_end"])
        self.assertEqual(r["nav"], 1_000_665_602)

        c = half_buy()
        c["marks"]["TEST_C"] = None
        r = cash(c)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["cash_end"], 545_146_566)
        self.assertEqual(sum(r["claims_end"].values()), 120_119_036)
        self.assertIsNone(r["nav"])

    def test_three_protected_queues_separate_cash_and_nav(self):
        result = study()
        self.assertEqual(result["summary"]["overall"]["known"], 18)
        self.assertEqual(result["summary"]["overall"]["max_premature_before_buys"], 140_119_036)
        pairs = result["comparisons"]
        b = pairs["B"]["guard_half"]
        self.assertEqual(b["cash_retained"], 337_911_343)
        self.assertEqual(b["equity_change"], -338_660_000)
        self.assertEqual(b["nav_change"], -748_657)
        self.assertEqual(pairs["B"]["guard_none"]["nav_change"], -395_223)
        self.assertEqual(pairs["H"]["guard_half"]["nav_change"], 1_788_283)
        self.assertEqual(pairs["M"]["guard_none"]["nav_change"], 4_603_198)
        self.assertTrue(all(row["claims_change"] == 0 for group in pairs.values() for row in group.values()))


if __name__ == "__main__":
    unittest.main()
