from copy import deepcopy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r198 import feed
from r198.results.sol_1.api import limits


USD = feed.USD


def sample(cash, old, claims=None, mark=100, close_mark=100):
    claims = {} if claims is None else claims
    return {
        "step": 80, "cash": cash, "old": old, "claims": claims,
        "nav": cash + sum(claims.values()) + sum(old.values()) * mark * feed.CENT,
        "marks": dict.fromkeys(old, mark), "active": list(old),
        "next": {"step": 81, "active": list(old), "marks": dict.fromkeys(old, close_mark)},
        "credits": dict.fromkeys(claims, True), "dividends": dict.fromkeys(old, 0),
        "sales": {}, "buys": {},
    }


class LimitsTest(unittest.TestCase):
    def test_commission_on_other_position_breaks_equality_and_right_restores_it(self):
        a, b = "TEST_A", "TEST_B"
        s = sample(7_500_000, {a: 1, b: 1}, {"79/D/TEST_B": 500_000})
        s["next"]["active"] = [b]
        s["sales"][b] = {"qty": -1, "price": 100, "fee": 300, "net": 999_700}
        s["dividends"][a] = 1000
        result = limits(s)
        mark, close = (result["stages"]["SALES"][moment] for moment in ("mark", "close"))
        self.assertTrue(result["stages"]["HOLD"]["mark"]["caps_ok"])
        self.assertEqual((mark["margin10"], close["margin10"]), (-300, 700))
        self.assertEqual((mark["margin80"], close["margin80"]), (34_998_800, 35_002_800))
        self.assertEqual((mark["exit_ok"], close["exit_ok"], close["inactive"]), (True, False, [a]))
        self.assertEqual(result["mark_transitions"]["sales"]["parts"]["fee"]["margin10"], -300)
        self.assertEqual(result["close_transitions"]["SALES"]["parts"]["credit"]["nav"], 0)
        self.assertEqual(result["credited"], 500_000)

    def test_exact_total_limit_and_empty_equity(self):
        s = sample(2_500_000, {f"TEST_{i}": 1 for i in range(10)}, close_mark=101)
        h = limits(s)["stages"]["HOLD"]
        self.assertTrue(h["mark"]["caps_ok"])
        self.assertEqual(h["mark"]["margin80"], 0)
        self.assertTrue(h["close"]["issue_ok"])
        self.assertFalse(h["close"]["caps_ok"])
        self.assertEqual(h["close"]["margin80"], -100_000)

        empty = limits(sample(USD, {}))["stages"]["DONE"]["close"]
        self.assertEqual((empty["equity"], empty["max_value"], empty["largest"]), (0, 0, []))
        self.assertTrue(empty["caps_ok"] and empty["exit_ok"])

    def test_saved_switch_and_reduced_buys(self):
        s = next(s for key, s in feed.cases() if key == "H/full")
        original = deepcopy(s)
        result = limits(s)
        h = result["stages"]["DONE"]
        self.assertEqual(h["mark"]["largest"], ["TEST_H"])
        self.assertEqual(h["close"]["largest"], ["TEST_C"])
        self.assertEqual((h["mark"]["margin10"], h["close"]["margin10"]), (1_750_881, -11_344_119))
        self.assertEqual(h["close"]["inactive"], ["TEST_F"])

        reduced = limits(feed.reduced(s, {}))
        self.assertEqual(reduced["stages"]["DONE"], reduced["stages"]["SALES"])
        self.assertTrue(reduced["stages"]["DONE"]["close"]["caps_ok"])
        self.assertTrue(reduced["stages"]["DONE"]["close"]["exit_ok"])
        partial = limits(feed.reduced(s, {"TEST_C": 3}))["stages"]
        self.assertEqual(partial["DONE"]["close"]["nav"] - partial["SALES"]["close"]["nav"], 147_300)
        self.assertTrue(partial["DONE"]["close"]["caps_ok"] and partial["DONE"]["close"]["exit_ok"])
        self.assertEqual(s, original)

    def test_missing_and_conflicting_input(self):
        s = sample(9 * USD, {"TEST_A": 1})
        self.assertEqual(limits(dict(s, dividends={}))["status"], "UNKNOWN")
        self.assertEqual(limits(dict(s, marks=None))["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP "):
            limits(dict(s, nav=s["nav"] + 1))


if __name__ == "__main__":
    unittest.main()
