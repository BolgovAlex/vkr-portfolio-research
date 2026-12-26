"""Авторские проверки изолированного денежного учета R49."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r49.results.sol_2 import run


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed, cls.tape, cls.examples = run._load(ROOT)

    def inputs(self, case, model, t):
        sample = self.examples[case][model]
        book = self.seed["books"][model]
        deal = {k: sample[k] for k in ("fills", "debit", "proceeds", "fees")} if t == 0 else {
            "fills": {}, "debit": 0, "proceeds": 0, "fees": 0,
        }
        marks = self.tape[case][t]["marks"]
        equity = sum(q * marks[sid] * 10_000 for sid, q in sample["after"].items() if q)
        return book, deal, equity, sample["grant"][t], sample["pay"][t]

    def step(self, case, model, calendar, t, state):
        book, deal, equity, grant, pay = self.inputs(case, model, t)
        return run.ledger(book, state, t, self.seed["settlement_days"][calendar], deal, equity, grant, pay)

    def uninterrupted(self, case, model, calendar):
        rows = []
        previous = None
        for t in range(5):
            previous = self.step(case, model, calendar, t, previous)
            rows.append(previous)
        return rows

    def test_two_calendars_release_once_after_second_settlement(self):
        normal = self.uninterrupted("MARK", "H", "REGULAR")
        gap = self.uninterrupted("MARK", "H", "GAP")
        amount = self.examples["MARK"]["H"]["proceeds"]
        self.assertEqual([row["released"] for row in normal], [0, 0, 0, amount, 0])
        self.assertEqual([row["released"] for row in gap], [0, 0, 0, 0, amount])
        self.assertEqual([row["nav"] for row in normal], [row["nav"] for row in gap])
        self.assertEqual(normal[2]["pending"], amount)
        self.assertEqual(gap[3]["pending"], amount)
        self.assertEqual(normal[3]["opening"] - gap[3]["opening"], amount)
        self.assertEqual(normal[4]["opening"], gap[4]["opening"])
        self.assertEqual((normal[3]["release_day"], gap[4]["release_day"]), (None, None))

    def test_json_roundtrip_resume_after_d1_and_d2(self):
        for calendar in ("REGULAR", "GAP"):
            expected = self.uninterrupted("SELL_ONLY", "M", calendar)
            for stop in (1, 2):
                previous = json.loads(json.dumps(expected[stop], sort_keys=True))
                for t in range(stop + 1, 5):
                    previous = self.step("SELL_ONLY", "M", calendar, t, previous)
                    self.assertEqual(previous, expected[t])

    def test_opening_cash_excludes_today_payment_and_sale(self):
        book, deal, equity, grant, pay = self.inputs("MARK", "H", 0)
        frozen = deepcopy((book, deal))
        a = run.ledger(book, None, 0, [1, 2], deal, equity, grant, pay)
        self.assertEqual((a["opening"], a["released"], a["pending"]), (book["cash"], 0, deal["proceeds"]))
        self.assertEqual(a["cash"], book["cash"] - deal["debit"] + pay)
        self.assertEqual(a["rights"], sum(r["amount"] for r in book["rights"]) + grant - pay)
        prior = deepcopy(a)
        b = self.step("MARK", "H", "REGULAR", 1, a)
        self.assertEqual(b["opening"], a["cash"])
        self.assertEqual((book, deal), frozen)
        self.assertEqual(a, prior)

    def test_duplicate_day_and_nonconsecutive_state_refuse_atomically(self):
        state = self.step("MARK", "H", "REGULAR", 0, None)
        before = deepcopy(state)
        with self.assertRaisesRegex(ValueError, "state must be None"):
            self.step("MARK", "H", "REGULAR", 0, state)
        with self.assertRaisesRegex(ValueError, "state.t"):
            self.step("MARK", "H", "REGULAR", 2, state)
        self.assertEqual(state, before)

    def test_calendar_or_book_cannot_change_mid_chain(self):
        state = self.step("MARK", "H", "REGULAR", 0, None)
        with self.assertRaisesRegex(ValueError, "state.settlement_days"):
            self.step("MARK", "H", "GAP", 1, state)
        with self.assertRaisesRegex(ValueError, "book_sha256"):
            self.step("MARK", "B", "REGULAR", 1, state)

    def test_reserve_cannot_be_funded_from_receipts_or_sales(self):
        book, deal, equity, grant, pay = self.inputs("MARK", "H", 0)
        book = deepcopy(book)
        book["cash"] = book["reserve"] - 1
        self.assertGreater(deal["proceeds"] + pay, 1)
        with self.assertRaisesRegex(ValueError, "D0 reserve"):
            run.ledger(book, None, 0, [1, 2], deal, equity, grant, pay)
        self.assertEqual(book["cash"], book["reserve"] - 1)

    def test_nonzero_trade_after_d0_and_excess_pay_fail(self):
        state = self.step("MARK", "H", "REGULAR", 0, None)
        book, deal, equity, grant, pay = self.inputs("MARK", "H", 1)
        with self.assertRaisesRegex(ValueError, "deal after D0"):
            run.ledger(book, state, 1, [1, 2], dict(deal, proceeds=1), equity, grant, pay)
        with self.assertRaisesRegex(ValueError, "pay exceeds"):
            run.ledger(book, state, 1, [1, 2], deal, equity, grant, state["rights"] + grant + 1)

    def test_no_sales_has_no_release_day_and_missing_calendar_fails_for_sale(self):
        rows = self.uninterrupted("NONE", "B", "REGULAR")
        self.assertTrue(all(row["release_day"] is None and row["pending"] == 0 for row in rows))
        book, deal, equity, grant, pay = self.inputs("MARK", "H", 0)
        with self.assertRaisesRegex(ValueError, "lacks two sessions"):
            run.ledger(book, None, 0, [1], deal, equity, grant, pay)

    def test_opening_bias_counts_paying_right_once(self):
        rows, _ = run._day_rows(
            "MARK", "H", "REGULAR", self.seed["books"]["H"], self.seed["settlement_days"]["REGULAR"],
            self.tape["MARK"], self.examples["MARK"]["H"],
        )
        d0 = rows[0]
        self.assertGreater(d0["pay"], 0)
        old_rights = sum(row["amount"] for row in self.seed["books"]["H"]["rights"])
        self.assertEqual(d0["buying_power_overstatement"], d0["proceeds_today"] + old_rights + d0["grant"])
        self.assertEqual(rows[3]["pending_prior_after_release"], 0)

    def test_exact_obligation_partition_and_cutoffs(self):
        openings = {"REGULAR": [10, 20, 50, 60], "GAP": [10, 20, 23, 60]}
        intervals = run.obligation_intervals(openings)
        self.assertEqual([(r["lower"], r["upper"], r["first_regular"], r["first_gap"]) for r in intervals], [
            (0, 10, 1, 1), (10, 20, 2, 2), (20, 23, 3, 3), (23, 50, 3, 4), (50, 60, 4, 4),
            (60, "UNBOUNDED", "OUTSIDE_WINDOW", "OUTSIDE_WINDOW"),
        ])
        self.assertEqual(intervals[0]["lower_included"], "YES")
        self.assertEqual(intervals[3]["lower_included"], "NO")
        self.assertEqual(intervals[3]["upper_included"], "YES")


if __name__ == "__main__":
    unittest.main()
