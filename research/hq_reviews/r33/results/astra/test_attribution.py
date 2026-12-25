"""Авторские проверки на начальном фрагменте и отдельных искусственных состояниях"""
from dataclasses import replace
from fractions import Fraction as Q
import json
from contextlib import redirect_stdout
from io import StringIO
import tempfile
from itertools import islice
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r33.results.astra import attribution as a, source as s, run


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s.audit()
        cls.days, cls.symbols = s.schedule()
        cls.books = {m:s.opening(m, cls.days) for m in "HBM"}
        cls.docs = list(islice(s.february.documents(), 4))

    def refused(self, rows, docs, status, last):
        with self.assertRaises(s.Halt) as caught:
            a.collect(self.books, self.symbols, rows, docs)
        self.assertEqual((caught.exception.status, caught.exception.last_confirmed), (status, last))

    def test_initial_nav_from_components(self):
        first, _ = s.current(self.days[0], self.docs[0], self.symbols)
        for book in self.books.values():
            state = book.account
            value = state.cash + sum(r.amount for r in state.rights) + sum(r.net for r in state.queue)
            value += sum(n*first[sid] for sid,n in state.positions)
            self.assertEqual(value, book.nav)
            self.assertTrue(all(r.release == "2020-02-06" > r.due for r in state.queue))

    def test_opening_account_mismatch(self):
        changed = replace(self.books["H"], nav=self.books["H"].nav + 1)
        with patch.dict(self.books, H=changed):
            self.refused(self.days, self.docs, "STOP", None)

    def test_queue_substitution(self):
        pair, pin = s.february.load("H")
        swapped = replace(pair, queue=s.february.load("M")[0].queue)
        with patch.object(s.february, "load", return_value=(swapped, pin)):
            with self.assertRaises(ValueError):
                s.opening("H", self.days)

    def test_missing_session_and_repeated_day(self):
        self.refused(self.days, self.docs[:2], "UNKNOWN", "2020-02-04")
        self.refused(self.days, self.docs[:2]+self.docs[1:2], "STOP", "2020-02-04")

    def test_missing_empty_document_and_wrong_pins_stop_before_next_day(self):
        date, events, marks = self.docs[1]
        for left, right, status in ((None, marks, "UNKNOWN"), (events, None, "UNKNOWN"),
                                    (events+b" ", marks, "STOP"), (events, marks+b" ", "STOP")):
            def stream():
                yield self.docs[0]
                yield date, left, right
                raise AssertionError("unconfirmed day consumed next document")
            self.refused(self.days, stream(), status, s.FIRST)

    def mutation(self, field, modify, status):
        index = 1 if field == "source" else 2
        doc = list(self.docs[3])
        data = json.loads(doc[index])
        modify(data)
        doc[index] = s.february.encode(data)
        rows = list(self.days)
        rows[3] = dict(rows[3], **{field+"_sha256":s.digest(doc[index])})
        self.refused(rows, self.docs[:3]+[doc], status, "2020-02-05")

    def test_missing_price_is_not_zero(self):
        self.mutation("prices", lambda d:d["marks"].pop("CUSIP.337932107"), "UNKNOWN")
        self.mutation("prices", lambda d:d["marks"].update({"CUSIP.337932107":"0"}), "STOP")

    def test_invalid_event_even_without_position(self):
        self.mutation("source", lambda d:d["events"][0].update(basis_failure="True"), "STOP")
        self.mutation("source", lambda d:d["events"][0].update(scheduled_date=""), "UNKNOWN")
        self.mutation("source", lambda d:d["events"][0].update(date="2020-02-07"), "STOP")
        self.mutation("source", lambda d:d["events"].__setitem__(1, d["events"][0]), "STOP")

    def test_current_terms_use_only_given_day(self):
        with patch.object(Path, "open", side_effect=AssertionError("unexpected file")):
            _, events = s.current(self.days[3], self.docs[3], self.symbols)
            cost, fe = s.claims(self.books["H"], self.docs[3][0], events)
        self.assertEqual((cost.amount, fe.amount), (0, 175*Q("0.39")))

    def test_payment_and_sales_only_change_categories(self):
        marks, _ = s.current(self.days[0], self.docs[0], self.symbols)
        for book in self.books.values():
            close, shift = a.timing(book, marks, [])
            self.assertEqual(close["end_usd"], book.nav)
            self.assertEqual(close["pending_usd"], 0)
            self.assertGreater(shift["open_rights_delta_usd"], 0)
            self.assertEqual(shift["nav_delta_usd"], 0)
            repeated = book.account.rights + (book.account.rights[0],)
            with self.assertRaises(s.Halt):
                a.components(book, marks, [], repeated)

    def test_distinct_denominators_and_log_units(self):
        issues = {"B":{"x":dict(symbol="X", price_return=Q(1,10), rights_return=Q(1,100)),
                       "y":dict(symbol="Y", price_return=Q(-1,20), rights_return=0)},
                  "H":{"x":dict(symbol="X", price_return=0, rights_return=0),
                       "y":dict(symbol="Y", price_return=0, rights_return=0)}}
        totals = {"B":dict(simple_return=Q(6,100), start_usd=Q(100), end_usd=Q(106)),
                  "H":dict(simple_return=0, start_usd=Q(125), end_usd=Q(125))}
        result = a.compare("B", "H", issues, totals)[-1]
        self.assertEqual(result["simple_gap"], Q(3,50))
        self.assertEqual(result["log_gap_bp"], "582.689081239758")
        self.assertEqual((result["top_positive"], result["top_negative"]), ("X", "Y"))

    def test_output_keeps_only_refusal_after_missing_price(self):
        doc = self.docs[1]
        with tempfile.TemporaryDirectory() as name, redirect_stdout(StringIO()):
            out = Path(name)/"out"
            with patch.object(s.february, "documents", return_value=[self.docs[0], (doc[0], doc[1], None)]):
                self.assertEqual(run.run(s.ROOT, out), 3)
            self.assertEqual([p.name for p in out.iterdir()], ["result.json"])
            self.assertEqual(json.loads((out/"result.json").read_bytes())["last_confirmed_date"], s.FIRST)


if __name__ == "__main__":
    unittest.main()
