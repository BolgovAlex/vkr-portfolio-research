from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r184 import feed
from run import main


class FinishTest(unittest.TestCase):
    def setUp(self):
        self.book = feed.initial()
        self.ex = feed.example()
        self.end = feed.closing()
        self.next_bar = self.end["next"]

    def finish(self, book=None, buys=None, payments=None, next_bar=None):
        return api.finish(
            self.book if book is None else book,
            self.ex["sales"],
            self.ex["buys"] if buys is None else buys,
            self.ex["payments"] if payments is None else payments,
            self.next_bar if next_bar is None else next_bar,
        )

    def test_published_example_reconciles(self):
        original = deepcopy((self.book, self.ex, self.end))
        ctx = feed.snapshot(self.book)
        p = self.ex["payments"]
        self.assertEqual(p["credited"], sum(v for k, v in ctx["claims"].items() if self.end["credits"][k]))
        self.assertEqual(p["earned"], sum(q * self.end["dividends"][k] for k, q in ctx["old"].items()))

        r = self.finish()
        self.assertEqual((r["nav"], r["fees"], r["slippage"], r["repricing"], r["residual"]),
                         (1_001_853_736, 51_264, 120_000, 1_750_000, 0))
        b = r["book"]
        self.assertEqual(b["cash"], 738_984_700)
        self.assertEqual(b["old"], {"TEST_A": 9, "TEST_C": 17})
        self.assertEqual(sum(b["claims"].values()), 120_119_036)
        self.assertEqual([x["step"] for x in b["history"]], list(range(1, 74)))
        self.assertFalse(r["breach80"] or r["breach10"])
        self.assertEqual(feed.snapshot(b)["nav"], r["nav"])
        self.assertEqual((self.book, self.ex, self.end), original)
        self.assertIsNot(b["history"][-1]["marks"], self.next_bar["marks"])

    def test_cash_boundary_uses_neither_sales_nor_later_credit(self):
        cash_required = -sum(row["net"] for row in self.ex["buys"].values())
        with self.assertRaisesRegex(ValueError, "^STOP"):
            self.finish(book={**self.book, "cash": cash_required - 1})
        r = self.finish(book={**self.book, "cash": cash_required})
        self.assertEqual(r["book"]["cash"], self.ex["payments"]["credited"])
        self.assertEqual(r["residual"], 0)

    def test_zero_response_and_missing_price(self):
        zero = {"qty": 0, "price": None, "fee": 0, "net": 0}
        r = self.finish(buys={"TEST_C": zero})
        self.assertNotIn("TEST_C", r["book"]["old"])
        self.assertEqual(r["book"]["cash"], self.book["cash"] + self.ex["payments"]["credited"])
        self.assertEqual(r["residual"], 0)
        incomplete = {"TEST_C": {**self.ex["buys"]["TEST_C"], "price": None}}
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            self.finish(buys=incomplete)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            self.finish(buys={"TEST_C": {**zero, "fee": True}})

    def test_missing_closing_can_be_retried_without_changing_books(self):
        incomplete = deepcopy(self.next_bar)
        del incomplete["marks"]["TEST_C"]
        before = deepcopy(self.book)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            self.finish(next_bar=incomplete)
        self.assertEqual(self.book, before)
        self.assertEqual(self.finish()["residual"], 0)
        with TemporaryDirectory() as work, patch.object(feed, "closing", return_value={
            **self.end, "next": incomplete,
        }):
            out = Path(work) / "report"
            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main([str(HERE.parents[5]), str(out)]), 1)
            self.assertEqual(stdout.getvalue(), "UNKNOWN\n")
            self.assertFalse(out.exists())

    def test_rejects_relabelled_claim_even_with_unchanged_total(self):
        p = deepcopy(self.ex["payments"])
        p["claims"]["72/S/TEST_C"] = p["claims"].pop("72/S/TEST_A")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            self.finish(payments=p)
        b = self.finish()["book"]
        later = {**b["history"][-1], "step": b["step"] + 1}
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.finish(b, {}, {}, self.ex["payments"], later)

    def test_save_validates_and_only_creates_a_new_file(self):
        b = self.finish()["book"]
        with TemporaryDirectory() as work:
            path = Path(work) / "account.json"
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                api.load(path)
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.save(path, {**b, "cash": -1})
            self.assertFalse(path.exists())
            api.save(path, b)
            raw = path.read_bytes()
            self.assertEqual(api.load(path), b)
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.save(path, {**b, "cash": b["cash"] + 1})
            self.assertEqual(path.read_bytes(), raw)

    def test_retained_payment_full_buy_and_continuation(self):
        r = api.study()
        self.assertEqual(r["unpaid"]["nav_delta_vs_partial"], 0)
        self.assertEqual(r["unpaid"]["cash_delta_vs_partial"], -20_000_000)
        self.assertEqual(r["unpaid"]["claims_total"] - r["partial"]["claims_total"], 20_000_000)
        self.assertTrue(r["full_purchase"]["at_signal"]["cash_sufficient"])
        self.assertFalse(r["full_purchase"]["at_signal"]["breach10"])
        self.assertTrue(r["full_purchase"]["at_close"]["breach10"])
        self.assertEqual(r["full_purchase"]["at_close"]["residual"], 0)
        later = r["continued_from_file"]
        self.assertEqual((later["history_first"], later["history_last"]), (2, 74))
        self.assertEqual((later["cash"], later["claims_total"], later["nav"], later["residual"]),
                         (758_958_706, 100_145_030, 1_001_853_736, 0))
        self.assertNotIn(later["paid_claim"], later["claims"])
