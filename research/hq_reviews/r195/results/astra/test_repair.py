"""Авторские проверки на TEST и отдельных граничных примерах"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r195 import feed
from r195.results.astra import api


def singles(marks, cash):
    return {
        "step": 72,
        "cash": cash,
        "claims": {},
        "old": dict.fromkeys(marks, 1),
        "marks": marks,
        "active": list(marks),
        "nav": cash + sum(marks.values()) * feed.CENT,
    }


class RepairTest(unittest.TestCase):
    def test_closed_accounts(self):
        result = api.study()
        cases = result["cases"]
        self.assertEqual(len(cases), 54)
        self.assertEqual(result["summary"]["same_vector"], 54)
        self.assertEqual(result["summary"]["pass"], 54)
        self.assertEqual(result["summary"]["no_sale"], 3)
        for key, s, rule, _ in feed.cases():
            row = cases[key]
            self.assertEqual(row["sells"], feed.once(s, rule))
            self.assertEqual(row["iterations"], int(bool(row["sells"])))
            self.assertEqual(row["status"], "PASS")
            self.assertGreaterEqual(row["margin80_x10"], 0)
            self.assertGreaterEqual(row["margin10_x10"], 0)
        h = cases["H/full/exit/10"]
        self.assertEqual(h["sells"], {"TEST_C": 1, "TEST_F": 2})
        self.assertEqual(h["fee"], (305 + 2 * 3771) * 3)
        self.assertEqual(h["slippage"], 2 * 3 * feed.CENT)
        self.assertEqual(h["nav"], 995_072_340)
        # После сокращения TEST_C наибольшая позиция уже TEST_G
        largest = max(32 * 305, 2 * 4895)
        self.assertEqual(h["margin10_x10"], 995_072_340 - 10 * largest * feed.CENT)

    def test_exit_cost_across_one_cent(self):
        s = next(s for k, s, _, _ in feed.cases() if k == "H/full/exit/10")
        original = deepcopy(s)
        self.assertEqual(api.repair(s, "caps", 10, 1135 * feed.CENT)["sells"], {})
        for cents in (1135, 1142):
            r = api.repair(s, "exit", 10, cents * feed.CENT)
            self.assertEqual(r["sells"], {"TEST_F": 2, "TEST_C": 1})
            self.assertEqual(r["iterations"], 2)
        r = api.repair(s, "exit", 10, 1143 * feed.CENT)
        self.assertEqual(r["sells"], {"TEST_F": 2})
        self.assertEqual(r["margin10_x10"], 3255)
        self.assertEqual(s, original)

    def test_fee_alone_forces_second_issue(self):
        s = singles({"TEST_A": 200, "TEST_B": 100}, 7 * feed.USD)
        self.assertEqual(feed.once(s, "caps"), {"TEST_A": 1})
        self.assertEqual(s["nav"] - 200 * 3 - 10 * feed.USD, -600)
        r = api.repair(s, "caps", 0)
        self.assertEqual(r["sells"], {"TEST_A": 1, "TEST_B": 1})
        self.assertEqual(r["iterations"], 2)
        self.assertEqual((r["slippage"], r["fee"], r["nav"]), (0, 900, 9_999_100))
        self.assertEqual(r["status"], "PASS")

    def test_total_breach_does_not_imply_impossibility(self):
        s = singles({f"TEST_{i}": 900 for i in range(9)}, 19 * feed.USD)
        r = api.repair(s, "caps", 10)
        self.assertEqual((r["status"], r["sells"]), ("ISSUE_ONLY", {}))
        self.assertEqual(r["margin80_x10"], -10 * feed.USD)
        for k in ("TEST_0", "TEST_1"):
            forced = dict(s, active=[i for i in s["active"] if i != k])
            r = api.repair(forced, "exit", 10)
            self.assertEqual((r["status"], r["sells"]), ("PASS", {k: 1}))

    def test_empty_holdings_and_equality(self):
        s = singles({"TEST_A": 100}, 9 * feed.USD)
        r = api.repair(s, "caps", 9999)
        self.assertEqual((r["status"], r["iterations"], r["margin10_x10"]), ("PASS", 0, 0))
        claim = dict(s, old={}, cash=0, claims={"71/S/TEST_A": s["nav"]})
        r = api.repair(claim, "exit", 0)
        self.assertEqual((r["nav"], r["fee"], r["sells"]), (s["nav"], 0, {}))

    def test_invalid_or_missing(self):
        s = singles({"TEST_A": 100}, 0)
        for bp, deposit in ((True, 0), (10000, 0), (0, False), (10, 1), (10, -feed.CENT)):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.repair(s, "caps", bp, deposit)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.repair(dict(s, marks={}), "caps", 10)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.repair(dict(s, nav=1), "caps", 10)


if __name__ == "__main__":
    unittest.main()
