"""Авторские проверки резерва, переоценки и времени TEST"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r204 import feed
from r204.results.sol_1 import api


def _case(key):
    return next(row for row in feed.cases() if row["id"] == key)


class ConstraintsTest(unittest.TestCase):
    def test_budget_is_known_before_answers_and_close(self):
        plan = feed.plans()["B"]
        queue = feed.queues()["B/guard"]
        with (
            patch.object(feed, "responses", side_effect=AssertionError("ответ на покупки")),
            patch.object(feed, "endings", side_effect=AssertionError("закрытие")),
        ):
            result = api.budget(plan, queue)
        self.assertEqual((result["reserve_initial"], result["reserve_gate"], result["reserve_protected"]),
                         (651_835_492, 651_835_492, 582_764_777))
        self.assertEqual(result["slack_protected"], 187_235_223)
        self.assertEqual(result["protection_cut"]["by_security"], {k: 1 for k in ("TEST_C", "TEST_E", "TEST_G", "TEST_H")})
        self.assertEqual(result["protection_cut"]["reserve_released"], 69_070_715)
        self.assertFalse(result["gate_at_limits"]["stress_ok"])
        self.assertTrue(result["protected_at_limits"]["stress_ok"])

    def test_gate_breach_before_purchases_and_no_charge_for_unsubmitted(self):
        budget = api.budget(feed.plans()["B"], feed.queues()["B/half"])
        self.assertEqual((budget["gate"], budget["gate_reason"]), ("BREACH", ["LIMIT_10"]))
        self.assertEqual(budget["postsale_risk"]["margin10_x10"], -12_997)
        self.assertEqual((budget["cash"], budget["claims_after_sales"]), (770_000_000, 29_987_003))
        self.assertEqual((budget["reserve_gate"], budget["gate_cut"]["shares"]), (0, 75))
        result = api.constraints(_case("B/half"))
        self.assertEqual((result["initial"], result["gate_effect"], result["protection"]), (0, -740_000, 0))

    def test_responses_to_one_queue_and_inclusive_radius(self):
        full, half, none = (api.constraints(_case(f"B/{mode}")) for mode in ("guard", "guard_half", "guard_none"))
        self.assertEqual([x["protection"] for x in (full, half, none)], [-1_650_000] * 3)
        self.assertEqual([x["margin10_x10"] for x in (full, half, none)], [25_414_259, 91_665_602, 92_019_036])
        self.assertEqual([x["guarantee"] for x in (full, half, none)], ["OUTSIDE", "OUTSIDE", "WITHIN"])
        self.assertEqual(none["lines"]["TEST_A"]["v"] - none["lines"]["TEST_A"]["m"], 10)
        self.assertEqual(none["outside"], [])
        self.assertTrue(all(x["at_fill"]["stress_ok"] for x in (full, half, none)))
        self.assertTrue(all(not x["breach10"] and not x["breach80"] for x in (full, half, none)))

    def test_unknown_ticket_is_not_inferred_from_accepted_quantity(self):
        c = _case("B/guard")
        c["protected"] = None
        del c["approved"]["TEST_C"]["a"]
        result = api.constraints(c)
        self.assertEqual((result["initial"], result["gate_effect"]), (0, 0))
        self.assertIsNone(result["protection"])
        self.assertEqual((result["status"], result["guarantee"]), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(result["margin10_x10"], 25_414_259)
        self.assertIsNone(api.budget(c, c)["reserve_protected"])

    def test_initial_cut_and_panel_counts(self):
        c = _case("B/guard")
        c["orders"]["TEST_C"]["n"] += 1
        c["orders"]["TEST_C"]["t"] += 1
        self.assertEqual(api.constraints(c)["initial"], 50_000)

        summary = api.study()["summary"]["overall"]
        self.assertEqual((summary["n"], summary["close_breach10"], summary["close_breach80"]), (18, 8, 0))
        self.assertEqual((summary["protected_breach10"], summary["protected_breach80"]), (0, 0))
        self.assertEqual(summary["protected_coverage"], {"WITHIN": 3, "OUTSIDE": 6, "UNKNOWN": 0})


if __name__ == "__main__":
    unittest.main()
