"""Авторские проверки допуска, описи и остановки сессии"""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_1.decision import DecisionInput
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27
from research.hq_reviews.r27.results.sol_2.checks import sample_order
from research.hq_reviews.r28.results.sol_2.assembly import (
    TERM_FIELDS, EventDay, assemble_window, inventory_bytes, make_handoff,
)
from research.hq_reviews.r28.results.sol_2.cases import (
    OLD_SID, anchor, empty_feed, invoke, old_right_feed, quote_fixture,
)


W = r27.Window("H","2020-05-29","2020-06-01","2020-06-04","SIGNAL",ledger.ON)
DATES = ("2020-06-01","2020-06-02","2020-06-03","2020-06-04","2020-06-05")
CAL = ledger.Calendar(DATES, {DATES[0]: ledger.Settlement(DATES[2],DATES[2],DATES[3])})
NO_RATES = r27.encode_csv(TERM_FIELDS,[])


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.opening = ledger.initial(W.model,W.signal,W.mode,"100000",{"TEST.A":1})
        self.calls = []
        self.quote = quote_fixture(W,{"TEST.A":"100"},self.calls)

    def test_bad_order_bytes_are_refused_before_any_source_call(self):
        snap = ledger.snapshot(self.opening)
        files = inputs.seal_files(W,[],[])
        trust = inputs.trusted(snap["sha256"],files)
        def unexpected(*args):
            raise AssertionError("источник вызван до допуска")
        result = assemble_window(W,CAL,snap,replace(files,orders=files.orders+b"\n"),trust,
                                 quote=unexpected,event_day=unexpected,
                                 origin_tape=NO_RATES,origin_sha256=sha256(NO_RATES).hexdigest(),
                                 through=DATES[0])
        self.assertEqual((result.status,result.issues[0]["reason"]),("STOP","orders_sha256_mismatch"))
        self.assertIsNone(result.checkpoint)

    def test_terms_are_checked_against_an_independent_sha(self):
        snap = ledger.snapshot(self.opening)
        files = inputs.seal_files(W,[],[])
        trust = inputs.trusted(snap["sha256"],files)
        result = assemble_window(W,CAL,snap,files,trust,quote=self.quote,event_day=lambda d:empty_feed(W,d),
                                 origin_tape=NO_RATES+b"\n",origin_sha256=sha256(NO_RATES).hexdigest(),
                                 through=DATES[0])
        self.assertEqual(result.issues[0]["reason"],"origin_terms_sha256_mismatch")
        self.assertEqual(self.calls,[])

    def test_quote_future_data_cannot_change_prefix(self):
        past, altered = [], []
        args = W,CAL,self.opening,NO_RATES
        a, _ = invoke(*args,quote_fixture(W,{"TEST.A":"100"},past),lambda d:empty_feed(W,d),through=DATES[1])
        b, _ = invoke(*args,quote_fixture(W,{"TEST.A":"100"},altered,late_from=DATES[1],late_value="1"),
                      lambda d:empty_feed(W,d),through=DATES[1])
        self.assertEqual(a,b)
        self.assertEqual(past,altered)
        self.assertEqual(past,[(DATES[0],"TEST.A"),(DATES[1],"TEST.A")])
        self.assertIsNone(a.handoff)

    def test_one_price_and_one_event_block_together_without_later_reads(self):
        stop = DATES[1]
        visited = []
        def feed(date):
            visited.append(date)
            c = dict(model=W.model,signal=W.signal,date=date,security_id="TEST.B",origin=date,
                     type=ledger.ENTITLEMENT,source_status="STOP",action_status="STOP",
                     action="accrual",reason="CASH_FAILURE")
            return replace(empty_feed(W,date),conditions=(c,) if date==stop else ())
        def quote(date,sid):
            answer = self.quote(date,sid)
            return dict(answer,status="UNKNOWN",value_usd=None,reason="NO_CLOSE") if date==stop else answer
        result, _ = invoke(W,CAL,self.opening,NO_RATES,quote,feed,through=DATES[2])
        self.assertEqual(result.status,"STOP")
        self.assertEqual({(q["security_id"],q["action"],q["status"]) for q in result.issues},
                         {("TEST.A","valuation","UNKNOWN"),("TEST.B","accrual","STOP")})
        self.assertEqual(result.last_valuation.date,DATES[0])
        self.assertIsNone(result.checkpoint)
        self.assertIsNone(result.checkpoint_sha256)
        self.assertEqual(visited,[DATES[0],DATES[1]])
        self.assertEqual(self.calls,[(DATES[0],"TEST.A"),(DATES[1],"TEST.A")])

    def test_rate_substitution_is_refused_even_on_the_same_zero_amount(self):
        old = ledger.Right(OLD_SID,"2020-05-28",DATES[1],ledger.money("0"))
        state = replace(self.opening,rights=(old,))
        tape = anchor(W,old,"0.65")
        def feed(date):
            return old_right_feed(W,date,old,"0.65","0.75")
        result, _ = invoke(W,CAL,state,tape,self.quote,feed,through=DATES[1])
        self.assertEqual((result.status,result.issues[0]["reason"]),("STOP","rate_or_date_differs_from_origin"))
        self.assertEqual(result.last_valuation.date,DATES[0])
        self.assertIsNone(result.checkpoint)

    def test_missing_anchored_entitlement_does_not_count_as_zero(self):
        new = ledger.Right("TEST.A",DATES[0],DATES[2],ledger.money("0.65"))
        result, _ = invoke(W,CAL,self.opening,anchor(W,new,"0.65"),self.quote,lambda d:empty_feed(W,d),
                           through=DATES[0])
        self.assertEqual((result.status,result.issues[0]["reason"]),("UNKNOWN","missing_anchored_entitlement"))
        self.assertIsNone(result.last_valuation)
        self.assertIsNone(result.checkpoint)

    def test_existing_unknown_settlement_survives_later_stop(self):
        order, fill = sample_order(W,"TEST.A",-1,-1,held=1)
        files = inputs.seal_files(W,[order],[fill])
        snap = ledger.snapshot(self.opening)
        unproved = replace(CAL,by_sale={})
        def feed(date):
            c = dict(model=W.model,signal=W.signal,date=date,security_id="TEST.B",origin=date,
                     type=ledger.ENTITLEMENT,source_status="STOP",action_status="STOP",reason="CASH_FAILURE")
            return replace(empty_feed(W,date),conditions=(c,) if date==DATES[1] else ())
        result = assemble_window(
            W,unproved,snap,files,inputs.trusted(snap["sha256"],files),quote=self.quote,event_day=feed,
            origin_tape=NO_RATES,origin_sha256=sha256(NO_RATES).hexdigest(),through=DATES[1]
        )
        self.assertEqual(result.status,"STOP")
        self.assertEqual({(r["date"],r["security_id"],r["status"],r["action"]) for r in result.issues},
                         {(DATES[0],"TEST.A","UNKNOWN","cash_release"),(DATES[1],"TEST.B","STOP","accrual")})
        self.assertEqual(result.last_valuation.unsettled,ledger.money("99.97"))
        self.assertIsNone(result.checkpoint)

    def test_scope_keeps_source_stop_even_with_claimed_action_pass(self):
        def feed(date):
            c = dict(model=W.model,signal=W.signal,date=date,security_id="TEST.B",origin=date,
                     type=ledger.ENTITLEMENT,source_status="STOP",action_status="PASS",
                     reason="UNAUTHORIZED_EXCEPTION")
            return replace(empty_feed(W,date),conditions=(c,))
        result, _ = invoke(W,CAL,self.opening,NO_RATES,self.quote,feed,through=DATES[0])
        self.assertEqual(result.status,"STOP")
        self.assertEqual(result.issues[0]["source_status"],"STOP")
        self.assertIsNone(result.handoff)

    def test_zero_trade_and_zero_position_require_no_quote(self):
        state = ledger.initial(W.model,W.signal,W.mode,"100000",{})
        result, _ = invoke(W,CAL,state,NO_RATES,self.quote,lambda d:empty_feed(W,d),through=DATES[0])
        self.assertEqual(result.status,"PASS")
        self.assertEqual(result.last_valuation.nav,100000)
        self.assertEqual(self.calls,[])

    def test_inventory_bytes_follow_catalog_and_binding_uses_snapshot_hash(self):
        state = dict(model="H",signal="2020-06-04",nav_usd="100000",settled_usd="100000",
                     unsettled_usd="0",rights_usd="0")
        decision = DecisionInput(state,(),())
        forecast_hash = "a"*64
        raw = inventory_bytes(decision,forecast_hash)
        doc = json.loads(raw)
        self.assertEqual(set(doc["hashes"]),{"state.csv","holdings.csv","marks.csv","forecast.json"})
        self.assertEqual(doc["hashes"]["state.csv"],sha256(intake.table([state],intake.STATE)).hexdigest())
        first = r27.WindowResult((),{},"b"*64,decision,(),0)
        second = replace(first,checkpoint_sha256="c"*64)
        a,b = (make_handoff(W,x,forecast_hash) for x in (first,second))
        self.assertEqual(a.inventory,b.inventory)
        self.assertNotEqual(a.binding_sha256,b.binding_sha256)
        self.assertEqual(a.snapshot_sha256,first.checkpoint_sha256)


if __name__ == "__main__":
    unittest.main()
