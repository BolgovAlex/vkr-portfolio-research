from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r185 import feed


class AccountTest(unittest.TestCase):
    def test_exact_usd_and_arbitrary_positions(self):
        source = feed.plan("H")["book"]
        history = source["history"]
        claim = f"{source['step'] - 1}/D/TEST_B"
        positions = {"TEST_A": 2}
        b = api.make_book(history, "100.123456", positions, {claim: "0.000007"})
        self.assertEqual(b["schema"], "TEST-184")
        r = api.account({"book": b})
        self.assertEqual(r, {
            "step": 72, "cash": 100_123_456, "nav": 120_123_463,
            "equity": 20_000_000, "claims_total": 7,
            "holdings": {"TEST_A": 2}, "marks": {"TEST_A": 1000}, "next_step": None,
        })
        b["history"][-1]["marks"]["TEST_A"] += 1
        b["old"]["TEST_A"] = 1
        self.assertEqual(history[-1]["marks"]["TEST_A"], 1000)
        self.assertEqual(positions["TEST_A"], 2)

    def test_usd_validation_and_unknown_history(self):
        book = feed.plan("H")["book"]
        history = book["history"]
        for value in (True, 1, 1.25, " 1", "+1", "-0", "1e2", ".1", "1.", "1.0000001"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^STOP"):
                api.make_book(history, value, {}, {})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.make_book(history, "1", {"TEST_A": True}, {})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.make_book(history, "1", {}, {"71/D/TEST_A": "0.000000"})
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.make_book(history[:-1], "1", {}, {})
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.make_book(history, None, {}, {})

    def test_intermediate_reports_use_no_later_documents(self):
        read = feed._doc
        for opener, expected, cash, holdings in (
            (lambda: feed.plan("H"), ["plan"], 770_000_000, {"TEST_A": 11, "TEST_B": 1}),
            (lambda: feed.sold("H", "half"), ["plan", "sales"], 770_000_000, {"TEST_A": 10, "TEST_B": 1}),
            (lambda: feed.traded("H", "half"), ["plan", "sales", "buys"], 770_000_000, {"TEST_A": 10, "TEST_B": 1}),
        ):
            seen = []

            def at_stage(name):
                seen.append(name)
                return read(name)

            with patch.object(feed, "_doc", at_stage):
                s = opener()
                before = deepcopy(s)
                r = api.account(s)
            self.assertEqual(seen, expected)
            self.assertEqual((r["cash"], r["holdings"], r["next_step"]), (cash, holdings, None))
            self.assertEqual(s, before)

        half = api.account(feed.sold("H", "half"))
        self.assertEqual((half["claims_total"], half["nav"]), (29_987_003, 999_987_003))
        self.assertEqual(api.account(feed.sold("H", "none")), api.account(feed.plan("H")))

    def test_incomplete_or_inconsistent_fills_stop(self):
        s = feed.sold("B", "full")
        sale = s["sales"]["sales"].pop("TEST_A")
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.account(s)
        s["sales"]["sales"]["TEST_A"] = {**sale, "net": sale["net"] + 1}
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.account(s)

    def test_cash_and_old_claims_must_match_confirmed_close(self):
        s = feed.closed("B", "full")
        r = api.account(s)
        self.assertEqual((r["step"], r["next_step"], r["cash"], r["nav"]), (72, 73, 138_164_508, 999_693_544))
        altered = deepcopy(s)
        altered["close"]["result"]["book"]["cash"] += 1
        altered["close"]["result"]["nav"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.account(altered)
        s["close"]["reply"]["data"]["credits"]["71/D/TEST_B"] = False
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.account(s)

    def test_nine_stages_and_saved_continuation(self):
        r = api.study()
        self.assertEqual([(c["model"], c["mode"]) for c in r["cases"]], [
            (m, mode) for m in feed.MODELS for mode in feed.MODES
        ])
        self.assertEqual(r["max_gap"], {
            "model": "B", "mode": "full", "stage": "buys", "step": 72,
            "cash": 118_164_508, "nav": 999_258_544, "gap": 881_094_036,
            "equity": 741_250_000, "claims_total": 139_844_036,
        })
        self.assertEqual(r["max_close_gap"]["gap"], 861_529_036)
        for case in r["cases"]:
            for stage in case["stages"].values():
                self.assertEqual(stage["gap"], stage["equity"] + stage["claims_total"])
            b = case["continued_from_file"]
            bridge = case["cash_to_next_signal"]
            close = case["stages"]["close"]
            self.assertEqual(b["account"], {**close, "step": close["next_step"], "next_step": None})
            self.assertEqual((b["history_first"], b["history_last"]), (1, 73))
            self.assertEqual(bridge["opening"] - bridge["spent_on_buys"] + bridge["credited"],
                             bridge["next_opening"])
        self.assertEqual(r["input_example"]["cash_usd"], "100.123456")
