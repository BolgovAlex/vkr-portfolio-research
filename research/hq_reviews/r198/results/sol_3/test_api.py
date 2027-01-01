from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r198 import feed
from r198.results.sol_3 import api


def closed_test():
    marks = {"TEST_A": 300, "TEST_B": 600, "TEST_D": 100}
    old = {"TEST_A": 2, "TEST_D": 3}
    cash = 100_000_000
    claims = {
        "85/D/TEST_A": 7_000_000,
        "85/S/TEST_D": 9_000_000,
        "85/S/TEST_A": 17_000_000,
        "85/D/TEST_D": 3_005_399,
    }
    active = list(marks)
    return {
        "step": 87,
        "old": old,
        "cash": cash,
        "claims": claims,
        "marks": marks,
        "active": active,
        "nav": cash + sum(claims.values()) + 900 * feed.CENT,
        "next": {"step": 88, "active": active.copy(), "marks": marks.copy()},
        "credits": {key: key == "85/D/TEST_D" for key in claims},
        "dividends": {"TEST_A": 4_000_000, "TEST_D": 0},
        "sales": {"TEST_A": {"qty": -2, "price": 300, "fee": 1_800, "net": 5_998_200}},
        "buys": {"TEST_B": {"qty": 3, "price": 600, "fee": 5_400, "net": -18_005_400}},
    }


class LiquidityTests(unittest.TestCase):
    def test_reference_cases_and_unreachable_target(self):
        report = api.study()
        cases = report["cases"]
        self.assertEqual(len(cases), 9)
        b = cases["B/full"]
        self.assertEqual((b["credited"], b["earned"]), (20_000_000, 275_000))
        hold, sales, done = (b["stages"][stage] for stage in feed.STAGES)
        self.assertEqual((hold["cash"], sales["cash"], done["cash"]), (
            790_000_000, 790_000_000, 138_164_508
        ))
        self.assertEqual((hold["claims"], sales["claims"], done["claims"]), (
            275_000, 120_119_036, 120_119_036
        ))
        self.assertEqual(done["before_credit"], 118_164_508)
        self.assertEqual(done["pending_sales"], 119_844_036)
        self.assertEqual(done["recovery"]["gap"], 631_835_492)
        self.assertEqual(done["recovery"]["residual"], 511_716_456)
        for method in ("divisible", "indivisible"):
            recovery = done["recovery"][method]
            self.assertEqual(recovery["status"], "PASS")
            self.assertFalse(recovery["feasible"])
            self.assertIsNone(recovery["amount"])
        totals = report["summary"]["stages"]
        self.assertEqual([totals[stage]["already_at_target"] for stage in feed.STAGES], [9, 9, 6])
        self.assertEqual(totals["DONE"]["unreachable"], 3)
        self.assertEqual(totals["DONE"]["max_residual"], 511_716_456)

    def test_whole_payment_witness_and_one_microdollar_boundary(self):
        s = closed_test()
        original = deepcopy(s)
        result = api.liquidity(s)
        self.assertEqual(s, original)
        self.assertEqual(result["earned_by_name"], {"TEST_A": 8_000_000, "TEST_D": 0})
        self.assertEqual(result["credited_claims"], {"85/D/TEST_D": 3_005_399})
        done = result["stages"]["DONE"]
        self.assertEqual(done["before_credit"], 81_994_600)
        self.assertEqual(done["cash"], 84_999_999)
        self.assertEqual(done["claims"], 46_998_200)
        remaining = done["remaining_claims"]
        self.assertNotIn("85/D/TEST_D", remaining)
        self.assertNotIn("87/D/TEST_D", remaining)
        self.assertEqual(remaining["87/D/TEST_A"], 8_000_000)
        self.assertEqual(remaining["87/S/TEST_A"], 5_998_200)

        recovery = done["recovery"]
        self.assertEqual(recovery["divisible"]["amount"], 15_000_001)
        self.assertEqual(recovery["divisible"]["fraction"], str(Fraction(15_000_001, 46_998_200)))
        whole = recovery["indivisible"]
        self.assertEqual(whole["amount"], 16_000_000)
        self.assertEqual(whole["overpay"], 999_999)
        self.assertEqual(whole["keys"], ["85/D/TEST_A", "85/S/TEST_D"])
        self.assertEqual(whole["amount"], sum(remaining[key] for key in whole["keys"]))

        s["claims"]["85/D/TEST_D"] += 1
        s["nav"] += 1
        exact = api.liquidity(s)["stages"]["DONE"]["recovery"]["indivisible"]
        self.assertEqual(exact["amount"], 15_000_000)
        self.assertEqual(exact["overpay"], 0)
        self.assertEqual(exact["keys"], ["85/D/TEST_A", "87/D/TEST_A"])

    def test_search_budget_preserves_proven_feasibility_and_cash(self):
        with patch.object(api, "MAX_SUBSET_TRANSITIONS", 0):
            result = api.liquidity(closed_test())
        done = result["stages"]["DONE"]
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(done["cash"], 84_999_999)
        self.assertEqual(done["recovery"]["residual"], 0)
        self.assertEqual(done["recovery"]["divisible"]["amount"], 15_000_001)
        whole = done["recovery"]["indivisible"]
        self.assertEqual(whole["status"], "UNKNOWN")
        self.assertEqual(whole["reason"], "search_budget")
        self.assertTrue(whole["feasible"])
        self.assertIsNone(whole["keys"])
        self.assertIsNone(whole["amount"])

    def test_zero_claims_and_missing_or_conflicting_input(self):
        s = closed_test()
        for field in ("old", "claims", "credits", "dividends", "sales", "buys"):
            s[field] = {}
        s["nav"] = s["cash"]
        whole = api.liquidity(s)["stages"]["DONE"]["recovery"]["indivisible"]
        self.assertEqual((whole["amount"], whole["keys"], whole["fraction"]), (0, [], None))
        self.assertEqual(whole["reason"], "no_remaining_claims")

        s = closed_test()
        s["credits"]["85/D/TEST_D"] = None
        self.assertEqual(api.liquidity(s)["status"], "UNKNOWN")
        s = closed_test()
        s["marks"]["TEST_A"] = None
        self.assertEqual(api.liquidity(s)["status"], "UNKNOWN")
        s = closed_test()
        s["buys"]["TEST_B"]["net"] -= 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.liquidity(s)


if __name__ == "__main__":
    unittest.main()
