"""Авторские проверки этапов кассы и подтверждения старого требования"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r185 import feed
from r185.results.sol_3.api import study, wallet


class WalletTests(unittest.TestCase):
    def test_isolated_stages_and_release_of_reserve(self):
        plan = feed.plan("H")
        sold = feed.sold("H", "full")
        bought = feed.traded("H", "full")
        states = (plan, sold, bought)
        saved = deepcopy(states)
        with (
            patch.object(feed, "_doc", side_effect=AssertionError),
            patch("r185.results.sol_3.api.events", side_effect=AssertionError),
        ):
            a, b, c = (wallet(s) for s in states)
        self.assertEqual(states, saved)
        self.assertEqual([x["available"] for x in (a, b, c)], [770_000_000, 770_000_000, 125_956_845])
        self.assertEqual([x["reserved"] for x in (a, b, c)], [644_043_155, 644_043_155, 0])
        self.assertEqual([x["free"] for x in (a, b, c)], [125_956_845] * 3)
        self.assertIsNone(a["sale_pending"])
        self.assertEqual([x["dividend_pending"] for x in (a, b, c)], [None] * 3)
        self.assertEqual(c["credited"], 0)
        self.assertEqual(c["rows"]["71/D/TEST_B"]["status"], "PENDING")

        d = wallet(feed.closed("H", "full"))
        self.assertEqual(d["available"], 145_956_845)
        self.assertEqual(d["credited"], 20_000_000)
        self.assertEqual(d["old_pending"], 0)
        self.assertEqual(d["sale_pending"], 119_844_036)
        self.assertEqual(d["dividend_pending"], 275_000)
        self.assertEqual(d["rows"]["71/D/TEST_B"], dict(amount=20_000_000, kind="D", status="PAID"))
        self.assertEqual(d["rows"]["72/S/TEST_B"]["status"], "PENDING")

    def test_explicit_refusal_is_zero_and_releases_preliminary_reserve(self):
        sold = wallet(feed.sold("M", "none"))
        self.assertEqual((sold["reserved"], sold["sale_pending"], sold["free"]), (0, 0, 770_000_000))
        self.assertEqual(list(sold["rows"]), ["71/D/TEST_B"])
        closed = wallet(feed.closed("M", "none"))
        self.assertEqual((closed["sale_pending"], closed["available"]), (0, 790_000_000))

    def test_missing_and_false_credit_do_not_act_as_paid(self):
        s = feed.closed("B", "full")
        close = s["close"]
        credits = close["reply"]["data"]["credits"]
        key = "71/D/TEST_B"
        del credits[key]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            wallet(s)

        credits[key] = False
        with self.assertRaisesRegex(ValueError, "^STOP"):
            wallet(s)
        payments, book = close["payments"], close["result"]["book"]
        payments["credited"] = 0
        payments["claims"][key] = 20_000_000
        book["cash"] -= 20_000_000
        book["claims"][key] = 20_000_000
        value = wallet(s)
        self.assertEqual((value["available"], value["old_pending"], value["credited"]),
                         (118_164_508, 20_000_000, 0))
        self.assertEqual(value["rows"][key]["status"], "PENDING")

    def test_both_premature_credit_amounts_across_all_paths(self):
        r = study()
        self.assertEqual(len(r["cases"]), 9)
        expected = {"full": (119_844_036, "1198.440360"),
                    "half": (9_987_003, "99.870030"), "none": (0, "0.000000")}
        for case in r["cases"]:
            with self.subTest(model=case["model"], mode=case["mode"]):
                early, repeat, hold = (case[k] for k in ("premature_sale", "repeated_credit", "without_confirmation"))
                self.assertEqual((early["overstatement"], early["bp"]), expected[case["mode"]])
                self.assertEqual((repeat["overstatement"], repeat["bp"]), (20_000_000, "200.000000"))
                self.assertEqual((hold["withheld"], hold["cash_excluding_credit"], hold["status"]),
                                 (20_000_000, case["stages"]["buys"]["available"], "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
