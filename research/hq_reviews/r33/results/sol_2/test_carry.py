"""Авторские проверки удержания, входов дня и закрытия 28.02"""

from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r30.results.sol_2.bridge import seal_pair
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest, encode
from research.hq_reviews.r33.results.sol_2 import carry, cases, fixtures
from research.hq_reviews.r33.results.sol_2.pinned import FIRST, LAST, SIGNAL


LMT = "CUSIP.539830109"


class CarryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = carry.context(ROOT)
        cls.bridge = cls.spec.bridge
        cls.days, cls.pairs = fixtures.prepare(cls.bridge, cls.spec.pins)
        cls.slot = cls.bridge.signals["nominal", "H", SIGNAL]
        cls.start, cls.before = cls.pairs["H"]
        cls.early = {}
        pair, pin = cls.start, cls.before
        for date in (cases.EMPTY, "2020-02-05", cases.RELEASE):
            step = carry.advance(ROOT, cls.slot, date, pair, pin, **fixtures.arguments(cls.days[date]))
            if not step.committed:
                raise AssertionError(step.issues)
            cls.early[date] = step
            pair, pin = step.snapshots, step.pin

    def unexpected(self, *args):
        self.fail("unexpected_dependent_call")

    def assertRollback(self, out, before, previous, status, reason):
        self.assertEqual((out.status, out.through, out.committed), (status, previous, False))
        self.assertEqual(out.snapshots, before)
        self.assertIsNone(out.handoff)
        self.assertIn(reason, {r["reason"] for r in out.issues})

    def test_receipt_initial_nav_uses_prices_on_03_02(self):
        entry = self.days[FIRST]
        w = self.bridge.grid.window(SIGNAL, "H", ledger.AFTER)
        marks = carry.prices(w, self.slot["path"], FIRST, entry.prices, entry.record["prices_sha256"], entry.record)
        account = ledger.restore(decode(self.start.account), self.bridge.calendar)
        self.assertEqual(ledger.measure(account, marks.marks).nav, ledger.money("102121.362347"))
        self.assertEqual(len(account.rights), 2)

    def test_empty_day_retains_all_old_rights(self):
        old = ledger.restore(decode(self.start.account), self.bridge.calendar)
        out = self.early[cases.EMPTY]
        new = ledger.restore(decode(out.snapshots.account), self.bridge.calendar)
        self.assertEqual(out.carried_terms, 2)
        self.assertEqual(out.session_terms, 0)
        self.assertEqual(out.events, ())
        self.assertEqual((old.cash, old.queue, old.rights), (new.cash, new.queue, new.rights))

    def test_sales_release_after_due_without_double_nav_effect(self):
        due, after = self.early["2020-02-05"], self.early[cases.RELEASE]
        expected = ledger.money("39078.832832")
        self.assertEqual(due.valuation.unsettled, expected)
        self.assertEqual(after.valuation.unsettled, 0)
        self.assertEqual(after.valuation.settled - due.valuation.settled, expected)
        new_rights = sum(ledger.money(e["amount_usd"]) for e in after.events if e["type"] == ledger.ENTITLEMENT)
        self.assertEqual(after.valuation.nav - due.valuation.nav,
                         after.valuation.equity - due.valuation.equity + new_rights)
        self.assertEqual(len(after.events), 2)

    def test_missing_empty_source_is_different_from_no_new_rights(self):
        entry = self.days[cases.EMPTY]
        args = fixtures.arguments(entry) | dict(source_day=None, provider=self.unexpected)
        out = carry.advance(ROOT, self.slot, cases.EMPTY, self.start, self.before, **args)
        self.assertRollback(out, self.start, FIRST, "UNKNOWN", "missing_source_document")

    def test_price_panel_rejects_all_other_dates(self):
        entry = self.days[LAST]
        w = self.bridge.grid.window(SIGNAL, "H", ledger.AFTER)
        frame = carry.prices(w, self.slot["path"], LAST, entry.prices, entry.record["prices_sha256"], entry.record)
        self.assertEqual(frame.quote(LAST, LMT)["status"], "OK")
        for outside in ("2020-02-27", "2020-02-29", "2020-03-02"):
            with self.subTest(date=outside), self.assertRaisesRegex(ValueError, "quote_date_outside_current_session"):
                frame.quote(outside, LMT)
        self.assertEqual(set(self.bridge.grid.marks), {LAST})

    def test_rehashed_prices_and_rate_substitution_stop(self):
        a = self.early["2020-02-05"]
        for date, pair, label in ((cases.EMPTY, (self.start, self.before), "rehashed_prices"),
                                  (cases.RELEASE, (a.snapshots, a.pin), "changed_rate")):
            with self.subTest(label=label):
                row, result = cases.refusal(ROOT, self.spec, self.days[date], pair, label)
                self.assertEqual(result.status, "STOP")
                self.assertEqual((row["account_before"], row["queue_before"]), (row["account_after"], row["queue_after"]))

    def test_missing_close_never_becomes_zero(self):
        row, out = cases.missing_held_close(ROOT, self.spec, self.days[cases.EMPTY])
        self.assertEqual((out.status, out.through), ("UNKNOWN", FIRST))
        self.assertEqual((row["account_before"], row["queue_before"]), (row["account_after"], row["queue_after"]))

    def test_old_right_removed_after_processing_rolls_back_both(self):
        old = self.early[cases.EMPTY]
        row, out = cases.lose_old_right(ROOT, self.spec, self.days["2020-02-05"], (old.snapshots, old.pin))
        self.assertRollback(out, old.snapshots, cases.EMPTY, "STOP", "queue_right_disappeared_or_unproved")
        self.assertEqual(row["provider_calls"], 1)

    def test_previous_pair_substitution_with_new_sha_is_refused(self):
        account = ledger.restore(decode(self.start.account), self.bridge.calendar)
        forged, pin, _ = seal_pair(self.slot, replace(account, cash=account.cash + 1), self.start.queue)
        args = fixtures.arguments(self.days[cases.EMPTY]) | dict(provider=self.unexpected)
        out = carry.advance(ROOT, self.slot, cases.EMPTY, forged, pin, **args)
        self.assertRollback(out, forged, "UNKNOWN", "STOP", "opening_pair_not_published")

    def test_only_approved_holding_sessions_can_advance(self):
        args = fixtures.arguments(self.days[FIRST]) | dict(provider=self.unexpected)
        out = carry.advance(ROOT, self.slot, FIRST, self.start, self.before, **args)
        self.assertRollback(out, self.start, "UNKNOWN", "STOP", "date_outside_fixed_holdings")
        following = self.bridge.signals["nominal", "H", LAST]
        out = carry.advance(ROOT, following, "2020-03-02", self.start, self.before, **args)
        self.assertRollback(out, self.start, "UNKNOWN", "STOP", "slot_outside_fixed_holdings")

    def test_28_02_new_right_is_in_next_handoff(self):
        previous = "2020-02-27"
        queue, _ = self.bridge.bundle.fixtures.empty_before(self.bridge.bundle.catalog, "H", SIGNAL, LAST)
        seed = ledger.initial("H", previous, ledger.AFTER, "100000", {LMT: 2})
        pair, pin, _ = seal_pair(self.slot, seed, queue)
        out = carry.advance(ROOT, self.slot, LAST, pair, pin, **fixtures.arguments(self.days[LAST]))
        self.assertTrue(out.committed, out.issues)
        self.assertEqual(out.valuation.rights, ledger.money("4.8"))
        self.assertEqual(out.valuation.settled, 100000)
        self.assertEqual(out.handoff.previous["slot"], self.slot)
        self.assertEqual(out.handoff.previous["inventory_sha256"], digest(out.handoff.inventory))
        self.assertEqual(out.handoff.previous["snapshot_sha256"], decode(out.snapshots.account)["sha256"])
        self.assertEqual(out.pin.account_sha256, digest(out.snapshots.account))
        self.assertNotEqual(out.pin.account_sha256, out.handoff.previous["snapshot_sha256"])
        self.assertEqual(json.loads(out.handoff.inventory)["signal"], LAST)

    def test_feb_release_cannot_be_posted_twice(self):
        closed = self.early[cases.RELEASE]
        args = fixtures.arguments(self.days[cases.RELEASE]) | dict(provider=self.unexpected)
        out = carry.advance(ROOT, self.slot, cases.RELEASE, closed.snapshots, closed.pin, **args)
        self.assertRollback(out, closed.snapshots, "UNKNOWN", "STOP", "previous_path_book_slot_or_session")


if __name__ == "__main__":
    unittest.main()
