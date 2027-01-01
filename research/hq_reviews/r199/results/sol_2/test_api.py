import sys
import unittest
from copy import deepcopy
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import confirm, sheet
from r199 import feed


A, B = "TEST_A", "TEST_B"
REQUEST = "TEST-199"
USD = feed.USD


def example(cash, claims, old, marks, buys):
    return {
        "step": 80,
        "cash": cash,
        "claims": claims,
        "old": old,
        "marks": marks,
        "nav": cash + claims + sum(q * marks[name] * feed.CENT for name, q in old.items()),
        "buys": buys,
    }


def reply(data, request=REQUEST, stage="buys"):
    return {"request": request, "stage": stage, "data": data}


class PurchaseTests(unittest.TestCase):
    def setUp(self):
        self.s = example(100 * USD, 200 * USD, {}, {A: 1000, B: 1000}, {A: [4, 1000], B: [2, 1000]})
        self.x = {A: 2}

    def test_orders_template_and_spending_under_partial_fills(self):
        before = deepcopy(self.s)
        decision = sheet(self.s, 100, self.x, REQUEST)
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["orders"], {A: [2, 1000]})
        self.assertEqual(decision["template"], reply({A: None, B: [0, None]}))
        self.assertEqual((decision["reserve"], decision["free"]), (20_006_000, 79_994_000))
        for values, spent in (([2, 1000], 20_006_000), ([1, 900], 9_002_700), ([0, None], 0)):
            answer = reply({B: [0, None], A: values})
            previous = deepcopy(answer)
            actual = confirm(self.s, 100, self.x, REQUEST, answer)
            self.assertTrue(actual["accepted"])
            self.assertEqual(actual["reply"], previous)
            self.assertEqual(answer, previous)
            self.assertEqual((actual["spent"], actual["free"], actual["released"]),
                             (spent, 100 * USD - spent, decision["reserve"] - spent))
        self.assertEqual(self.s, before)

    def test_wrong_request_cannot_restore_an_old_purchase(self):
        good = {A: [1, 1000], B: [0, None]}
        invalid = (
            reply(good, request="TEST-OTHER"),
            reply(good, stage="sales"),
            reply({A: [1, 1000]}),
            reply({**good, "TEST_NEW": [0, None]}),
            reply({**good, B: [1, 1000]}),
            reply({**good, A: [3, 1000]}),
            reply({**good, A: [1, 1001]}),
            reply({**good, A: [0, 1000]}),
            reply({**good, A: [True, 1000]}),
            reply({**good, A: [1, True]}),
        )
        for answer in invalid:
            with self.subTest(answer=answer):
                with self.assertRaisesRegex(ValueError, "^STOP$"):
                    confirm(self.s, 100, self.x, REQUEST, answer)

    def test_waiting_for_confirmation_differs_from_explicit_refusal(self):
        pending = sheet(self.s, 100, self.x, REQUEST)["template"]
        for answer in (None, pending):
            outcome = confirm(self.s, 100, self.x, REQUEST, answer)
            self.assertEqual(outcome["status"], "UNKNOWN")
            self.assertIsNone(outcome["spent"])
        deny = confirm(self.s, 100, self.x, REQUEST, reply({A: [0, None], B: [0, None]}))
        self.assertTrue(deny["accepted"])
        self.assertEqual(deny["spent"], 0)

    def test_rechecks_plan_even_when_reply_is_empty_and_old_orders_are_unchanged(self):
        original = feed.initial(self.s)
        decision = sheet(self.s, 100, original, REQUEST)
        self.assertFalse(decision["approved"])
        self.assertEqual(decision["orders"], {})
        self.assertIsNone(decision["template"])
        self.assertIn(A, decision["breaches"])
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            confirm(self.s, 100, original, REQUEST, reply({A: [0, None], B: [0, None]}))

    def test_zero_cash_and_robust_margin_pass_but_claims_cannot_fill_cash_gap(self):
        s = example(10_003_000, 90_900_000, {}, {A: 1000}, {A: [1, 1000]})
        self.assertEqual(feed.evaluate(s, 100, {A: 1})["margins"][A], 0)
        decision = sheet(s, 100, {A: 1}, REQUEST)
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["free"], 0)
        actual = confirm(s, 100, {A: 1}, REQUEST, reply({A: [1, 1000]}))
        self.assertEqual(actual["free"], 0)
        limited = {**s, "cash": s["cash"] - 1, "claims": s["claims"] + 1}
        rejected = sheet(limited, 100, {A: 1}, REQUEST)
        self.assertFalse(rejected["approved"])
        self.assertEqual(rejected["breaches"], ["CASH"])

    def test_empty_inherited_breach_and_unknown_input_are_distinct(self):
        unsafe = example(100 * USD, 0, {A: 10}, {A: 1000}, {})
        evaluated = sheet(unsafe, 100, {}, REQUEST)
        self.assertEqual(evaluated["status"], "PASS")
        self.assertFalse(evaluated["approved"])
        self.assertEqual(evaluated["reserve"], 0)
        self.assertIsNone(evaluated["template"])
        safe = example(USD, 0, {}, {}, {})
        empty = sheet(safe, 100, {}, REQUEST)
        self.assertTrue(empty["approved"])
        self.assertEqual(empty["template"], reply({}))
        self.assertTrue(confirm(safe, 100, {}, REQUEST, reply({}))["accepted"])
        unavailable = sheet(self.s, 100, None, REQUEST)
        self.assertEqual(unavailable["status"], "UNKNOWN")
        self.assertIsNone(unavailable["free"])


if __name__ == "__main__":
    unittest.main()
