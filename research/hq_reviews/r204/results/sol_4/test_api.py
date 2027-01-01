from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r204 import feed
from r204.results.sol_4 import api


def _fill(q, p):
    fee = feed.FEE_BP * abs(q) * p if q else 0
    return {"q": q, "price": p if q else None, "fee": fee, "net": -q * p * feed.CENT - fee}


def _state():
    return {
        "start": 1_000 * feed.USD, "step": 89, "next_step": 90, "protected": True,
        "orders": {
            "TEST_UP": {"h": 0, "t": 3, "n": 3, "s": 3, "m": 1000, "limit": 1001},
            "TEST_DOWN": {"h": 0, "t": 4, "n": 4, "s": 4, "m": 1000, "limit": 1000},
            "TEST_SALE": {"h": 2, "t": 0, "n": -2, "s": -2, "m": 1000, "limit": 999},
        },
        "approved": {"TEST_UP": {"g": 3, "a": 2}, "TEST_DOWN": {"g": 4, "a": 3}, "TEST_SALE": {"g": -2, "a": -2}},
        "fills": {"TEST_UP": _fill(1, 1001), "TEST_DOWN": _fill(2, 1000), "TEST_SALE": _fill(0, 0)},
        "marks": {"TEST_UP": 1002, "TEST_DOWN": 997, "TEST_SALE": 999},
    }


class HiddenTicketTest(unittest.TestCase):
    def test_exact_bounds_with_both_signs_and_a_fixed_sale(self):
        state = _state()
        results = []
        for up, down in product(range(1, 4), range(2, 5)):
            approved = {"TEST_UP": {"g": 3, "a": up}, "TEST_DOWN": {"g": 4, "a": down}, "TEST_SALE": {"g": -2, "a": -2}}
            results.append(api.execution(state | {"approved": approved}))
        bounds = api.without_ticket(state)
        for k in ("protection", "response"):
            a = [r[k] for r in results]
            self.assertEqual((bounds[k]["lo"], bounds[k]["hi"]), (min(a), max(a)))
        self.assertEqual((bounds["protection"]["lo"], bounds["protection"]["hi"]), (-60_000, 40_000))
        self.assertEqual((bounds["response"]["lo"], bounds["response"]["hi"]), (-40_000, 60_000))
        self.assertEqual(bounds["combined"], 0)
        self.assertFalse(bounds["money_unique"])
        self.assertEqual(bounds["rows"]["TEST_SALE"]["response"]["exact"], 20_000)
        self.assertEqual(bounds["rows"]["TEST_UP"]["possible_reply_statuses"], ["FILLED", "PARTIAL"])

    def test_no_ticket_flat_price_and_zero_reply(self):
        state = _state()
        state["marks"] |= {"TEST_UP": 1000, "TEST_DOWN": 1000}
        state["fills"]["TEST_UP"] = _fill(0, 0)
        stripped = {k: v for k, v in state.items() if k != "protected"}
        stripped["approved"] = {k: {"g": row["g"]} for k, row in state["approved"].items()}
        bounds = api.without_ticket(stripped)
        self.assertEqual(bounds, api.without_ticket(state))
        self.assertFalse(bounds["quantity_unique"])
        self.assertTrue(bounds["money_unique"])
        self.assertEqual((bounds["protection"]["exact"], bounds["response"]["exact"]), (0, 20_000))
        self.assertEqual(bounds["rows"]["TEST_UP"]["possible_reply_statuses"], ["NOT_SENT", "REFUSED"])

    def test_missing_mark_preserves_execution_and_fee_conflict_stops(self):
        state = _state()
        state["marks"]["TEST_UP"] = None
        actual = api.execution(state)
        bounds = api.without_ticket(state)
        self.assertEqual(actual["status"], "UNKNOWN")
        self.assertEqual(actual["execution"], 19_003)
        self.assertEqual(bounds["execution"], actual["execution"])
        self.assertIsNone(bounds["response"]["lo"])
        self.assertEqual(bounds["by_side"]["SELL"]["response"]["exact"], 20_000)
        state["fills"]["TEST_UP"]["fee"] = 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.without_ticket(state)

    def test_prepared_panel_key_example_and_breach(self):
        result = api.study()
        cases = result["cases"]
        self.assertEqual(len(cases), 18)
        self.assertEqual(result["summary"]["overall"]["ambiguous_quantity"], 8)
        self.assertEqual(result["summary"]["overall"]["ambiguous_money"], 8)
        b = cases["B/guard"]["execution"]
        self.assertEqual((b["price_gap"], b["fees"], b["execution"]), (460_000, 210_741, 670_741))
        self.assertEqual((b["response"], b["combined"]), (0, -1_650_000))
        bounds = cases["B/guard"]["without_ticket"]
        self.assertEqual((bounds["response"]["lo"], bounds["response"]["hi"]), (-1_700_000, 50_000))

        example = result["summary"]["same_reply_example"]
        self.assertEqual((example["id"], example["security"], example["reply"]["qty"]), ("B/guard", "TEST_C", 32))
        self.assertNotIn("status", example["reply"])
        self.assertEqual([x["response"] for x in example["alternatives"]], [0, 50_000])
        self.assertEqual([x["status"] for x in example["alternatives"]], ["FILLED", "PARTIAL"])

        half = cases["B/half"]["execution"]
        self.assertEqual(half["by_side"]["SELL"]["response"], 300_000)
        self.assertEqual(half["by_side"]["BUY"]["response"], 0)
        self.assertTrue(all(row["reply"]["status"] == "NOT_SENT" for row in half["rows"].values() if row["side"] == "BUY"))
