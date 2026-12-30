"""Авторские проверки на допущенной исторической ленте R124"""

import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from run import audit, summarize, tape


SHARED = Path(__file__).resolve().parents[2] / "shared"


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = audit(SHARED)
        cls.summary = summarize(cls.report)
        cls.focus = cls.summary["focus"]

    def test_all_300_closes_and_all_transitions(self):
        self.assertEqual((self.summary["first_signal"], self.summary["last_signal"]),
                         ("1996-12-31", "2021-11-30"))
        self.assertEqual((self.summary["warmup_months"], self.summary["signals"]), (83, 300))
        self.assertEqual((self.summary["event_rows"], self.summary["event_tickers"]), (16, 13))
        self.assertEqual(self.summary["latest_term_status"], {"KNOWN": 9, "PARTIAL": 1, "UNKNOWN": 3})
        self.assertEqual(self.summary["event_tickers_with_exit"], 13)
        self.assertEqual(self.summary["monthly_change_rows"], 14)
        self.assertEqual(sum(row["new_event_rows"] for row in self.report["closes"]), 16)
        self.assertEqual(self.summary["account_and_selection"], "STOP")

    def test_twx_and_mir_do_not_have_the_same_kind_of_evidence(self):
        twx, = self.focus["TWX-200101"]["signal_dates"]
        mir, = self.focus["MIR-201012"]["signal_dates"]
        self.assertEqual((twx["last_seen"], twx["exit_day"]), ("2000-12-29", "2001-01-31"))
        self.assertEqual((twx["event_day"], twx["whole_claim"], twx["fraction_claim"],
                          twx["successor_available_delta"]), ("2001-01-12", "1", "1/2", "0"))
        self.assertEqual((mir["last_seen"], mir["exit_day"]), ("2003-06-30", "2003-07-31"))
        self.assertEqual((mir["event_day"], mir["kind"], mir["state"], mir["terms_status"]),
                         ("2003-07-15", "VENUE", "UNKNOWN", "UNKNOWN"))
        self.assertIsNone(mir["cash_claim"])
        self.assertIsNone(mir["successor_available_delta"])

    def test_pending_then_replaced_for_three_cases(self):
        expected = {
            "AGC-200108": ("2001-08-29", "2001-08-30", "2001-08-31", "0", "579/1000"),
            "HET-200801": ("2008-01-28", "2008-01-29", "2008-01-31", "90", "0"),
            "CBE-201211": ("2012-11-30", "2012-12-03", "2012-12-31", "783/20", "77479/100000"),
        }
        for ticker, (first, last, closed, cash, fraction) in expected.items():
            with self.subTest(ticker=ticker):
                pending, replaced = self.focus[ticker]["event_dates"]
                self.assertEqual((pending["asof"], pending["state"], pending["cash_claim"]),
                                 (first, "PENDING", "UNKNOWN"))
                self.assertEqual((replaced["asof"], replaced["state"], replaced["cash_claim"],
                                  replaced["fraction_claim"]), (last, "REPLACED", cash, fraction))
                self.assertEqual((replaced["free_cash_delta"], replaced["successor_available_delta"]),
                                 ("0", "0"))
                self.assertIsNone(replaced["exit_day"])
                self.assertEqual(self.focus[ticker]["signal_dates"][-1]["exit_day"], closed)
        first, next_close = self.focus["CBE-201211"]["signal_dates"]
        self.assertEqual((first["asof"], first["last_seen"], first["exit_day"]),
                         ("2012-11-30", "2012-11-30", None))
        self.assertEqual((next_close["asof"], next_close["last_seen"], next_close["exit_day"]),
                         ("2012-12-31", "2012-11-30", "2012-12-31"))

    def test_material_legs_and_premature_availability_remain_separate(self):
        cmx = self.report["states"]["CMX-200703"]["event"]
        self.assertEqual((cmx["cash_claim"], cmx["special_claim"], cmx["whole_claim"],
                          cmx["fraction_claim"]), ("UNKNOWN", "15/2", "1", "67/100"))
        example = self.summary["premature_credit_example"]
        self.assertEqual(Fraction(example["premature_cash_overstatement_usd"]), Fraction("39.15"))
        self.assertEqual(Fraction(example["premature_available_shares_overstatement"]), Fraction("0.77479"))
        self.assertEqual((example["source_cash_available_delta_usd"],
                          example["source_successor_available_delta_shares"], example["actual_settlement"]),
                         ("0", "0", "UNKNOWN"))

    def test_real_november_prefix_never_reads_december_blocks(self):
        cutoff = "2012-11-30"
        opened = Counter()
        original = tape.blocks

        def verify_prefix(name, days, root):
            for block in original(name, days, root):
                self.assertLessEqual(block["day"], cutoff)
                opened[name] += 1
                yield block

        with patch.object(tape, "blocks", side_effect=verify_prefix):
            short = audit(SHARED, through=cutoff)
        self.assertEqual(opened["market"], opened["events"])
        self.assertEqual(opened["market"], short["warmup_months"] + len(short["closes"]))
        first = short["states"]["CBE-201211"]
        self.assertEqual((first["last_seen"], first["exit_day"], first["event"]["state"]),
                         (cutoff, None, "PENDING"))
        self.assertEqual(first["event"]["cash_claim"], "UNKNOWN")
        self.assertEqual(short["closes"], self.report["closes"][:len(short["closes"])])
        prefix_changes = [row for row in self.report["changes"] if row["asof"] <= cutoff]
        self.assertEqual(short["changes"], prefix_changes)
