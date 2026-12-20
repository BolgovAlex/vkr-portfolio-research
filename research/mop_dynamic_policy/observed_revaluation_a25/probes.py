"""Подмены строки сделки, комиссии, отметок и событий A25."""
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cash_a25 import ledger_evidence
from inputs_a25 import ROOT, archived_packets, calendar, market_scope, read_inputs
from market_inputs import load_market
from math_a25 import evaluate, replay_transitions, totals
from verify import issue_rows


class A25Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw, _ = read_inputs(ROOT)
        cls.sessions, cls.executions, cls.clearing = calendar(raw)
        packets, cls.books, _ = archived_packets(raw, cls.sessions, cls.executions)
        cls.packets = {(x.model, x.signal): x for x in packets}
        keys = market_scope(packets, cls.books, cls.sessions)
        cls.admitted, cls.daily, cls.events = load_market(raw, *keys)
        cls.days = set(cls.executions) | set(cls.executions.values())
        cls.evidence = {k: cls.rebuild(k, cls.events) for k in cls.books}

    @classmethod
    def rebuild(cls, model, events):
        return ledger_evidence(cls.books[model], events, cls.sessions, cls.clearing, cls.days)

    def evaluate(self, packet, *, admitted=None, daily=None, evidence=None):
        return evaluate(packet, self.admitted if admitted is None else admitted,
                        self.daily if daily is None else daily,
                        self.evidence[packet.model] if evidence is None else evidence)

    def test_refusal_cannot_be_charged_or_filled(self):
        failed = next(t for p in self.packets.values() for t in p.trades if t.status == "no_archived_fill")
        self.assertEqual(totals([failed], "actual", "actual"), (0, 0, 0))
        for corrupted in (replace(failed, fee=D("0.1")), replace(failed, qty=failed.submitted, price=failed.limit)):
            with self.assertRaises(ValueError):
                totals([corrupted], "actual", "actual")

    def test_reject_second_commission(self):
        t = next(t for p in self.packets.values() for t in p.trades if t.qty)
        with self.assertRaisesRegex(ValueError, "комиссия"):
            totals([replace(t, fee=t.fee * 2)], "actual", "actual")

    def test_missing_retained_close_mark_stops_only_close(self):
        packet = self.packets["H", "2020-02-28"]
        t = next(x for x in packet.trades if x.held and x.held + x.qty > 0)
        edited = dict(self.daily)
        edited.pop((packet.execution, t.sid))
        stages, _, _, _, _, details = self.evaluate(packet, daily=edited)
        self.assertEqual(stages["trade_price_fee"]["status"], "exact")
        self.assertEqual(stages["close"]["status"], "UNKNOWN")
        self.assertIn(t.sid, stages["close"]["reason"])
        self.assertEqual(details["missing_close_positions"], 1)
        self.assertEqual(details["close_cash_diff_usd"], 0)

    def test_fill_price_cannot_be_used_as_a_mark_source(self):
        packet = self.packets["B", "2020-02-28"]
        t = next(x for x in packet.trades if x.qty > 0 and x.held + x.qty > 0)
        edited = dict(self.daily)
        key = packet.execution, t.sid
        edited[key] = {**edited[key], "source": "archived_fill", "price": t.price}
        stages, _, _, _, _, _ = self.evaluate(packet, daily=edited)
        self.assertEqual(stages["close"]["status"], "UNKNOWN")

    def test_close_reconciliation_keeps_difference(self):
        packet = self.packets["B", "2020-02-28"]
        t = next(x for x in packet.trades if x.qty > 0)
        edited = dict(self.daily)
        key = packet.execution, t.sid
        edited[key] = {**edited[key], "price": edited[key]["price"] + 1}
        stages, _, _, _, _, details = self.evaluate(packet, daily=edited)
        self.assertEqual(stages["close"]["status"], "UNKNOWN")
        self.assertEqual(details["close_nav_diff_usd"], t.held + t.qty)

    def test_ex_event_at_open_uses_units_before_sale(self):
        packet = self.packets["H", "2020-07-31"]
        result = self.evaluate(packet)
        claim, = [e for e in result[4] if e["type"] == "dividend_entitlement"]
        self.assertEqual((claim["units_before_ex"], claim["amount_usd"]), (268, D("56.95")))
        self.assertEqual(result[3].get(claim["security_id"], 0), 0)
        edited = dict(self.events)
        key = packet.execution, claim["security_id"]
        edited[key] = {**edited[key], "kind": "UNKNOWN", "reason": "unconfirmed_quantity_event"}
        stages, _, _, _, _, _ = self.evaluate(packet, evidence=self.rebuild("H", edited))
        self.assertEqual(stages["trade_price_fee"]["status"], "exact")
        self.assertIn("unconfirmed_quantity_event", stages["close"]["reason"])

    def test_fe_payment_is_reclassification_and_cannot_precede_trade(self):
        packet = self.packets["H", "2020-02-28"]
        result = self.evaluate(packet)
        changes = [r for r in result[4] if r["type"] == "dividend_payment"]
        self.assertTrue(any(r["payable_or_release"] == "2020-03-01"
                            and r["effective_date"] == packet.execution and r["amount_usd"] == D("68.64")
                            for r in changes))
        d = result[5]
        self.assertEqual(d["new_claim_usd"], 0)
        self.assertEqual(d["close_nav_change_usd"], d["close_mark_effect_usd"])
        self.assertEqual(d["close_cash_from_inputs_usd"] - result[0]["trade_price_fee"]["settled_usd"], D("68.64"))

    def test_zero_candidate_missing_opening_mark_does_not_stop(self):
        packet = next(p for p in self.packets.values() if any(not t.held and not t.submitted for t in p.trades))
        t = next(x for x in packet.trades if not x.held and not x.submitted)
        edited = dict(self.admitted)
        edited.pop((packet.signal, t.sid))
        result = self.evaluate(packet, admitted=edited)
        self.assertEqual(result[0]["start"]["status"], "exact")
        self.assertEqual(result[0]["close"]["status"], "exact")
        self.assertEqual(result[1][t.sid]["reason"], "missing_signal_mark")

    def test_open_mark_gap_does_not_erase_direct_close(self):
        packet = self.packets["H", "2020-02-28"]
        t = next(x for x in packet.trades if x.held)
        edited = dict(self.daily)
        edited.pop((packet.signal, t.sid))
        result = self.evaluate(packet, daily=edited)
        self.assertEqual(result[0]["trade_price_fee"]["status"], "UNKNOWN")
        self.assertEqual(result[0]["close"]["status"], "exact")
        self.assertTrue(all(x["close_change_in_slack_usd"] is None
                            for x in issue_rows(packet, *result[:4])))
        self.assertFalse(replay_transitions(packet, result[0], result[5]))

    def test_hold_position_cannot_disappear(self):
        packet = self.packets["M", "2020-02-28"]
        index = next(i for i, t in enumerate(packet.trades) if t.held)
        with self.assertRaisesRegex(ValueError, "Исходный NAV"):
            self.evaluate(replace(packet, trades=packet.trades[:index] + packet.trades[index + 1:]))


if __name__ == "__main__":
    unittest.main()
