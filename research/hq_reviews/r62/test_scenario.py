"""Вымышленная бумага, право до торгов и погашение на отдельном закрытии"""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import scenario_day as day
from scenario_day import p, b

SIGNAL = "2019-12-31"
PRIOR, EX, PAY = "2020-01-02","2020-01-03","2020-01-06"
SID = "SYNTHETIC.TEST61"


def example(path):
    identity = dict(signal=SIGNAL,date=EX,security_id=SID)
    event = dict(identity,source_cash_usd="0.0",cash_per_share_usd="",event_type="dividends",
        source_status="unresolved_cash_amount_or_payment",cash_failure="True",basis_failure="False",
        scheduled_date="",usability="STOP",event_evidence="",pay_after_year="UNKNOWN",
        pay_after_window="UNKNOWN",actual_payment="UNKNOWN",cash_available="UNKNOWN")
    close = dict(identity,source_rows="1",source_status="conditional_nominal_vendor_close",
        source_close_usd="90.3",share_factor_from_anchor="1",cash_failure="true",basis_failure="false",
        unit="USD",unit_evidence="nominal_close_candidate_usd",admissible="UNKNOWN",
        admissible_close_usd="",reason="CASH_FAILURE")
    changes = {
        "event":dict(cash_per_share_usd="0.37",source_cash_usd="0.37",scheduled_date=PAY,
            source_status="cash_amount_and_payable_supported",cash_failure="False",usability="CONDITIONAL",
            event_evidence="SYNTHETIC.TEST61",pay_after_window="0",pay_after_year="0"),
        "close":dict(cash_failure="false",admissible="OK",admissible_close_usd="90.3",reason=""),
    }
    data = b.Data.__new__(b.Data)
    data.path = path
    data.days = [PRIOR,EX,PAY]
    data.grid = {SIGNAL:(data.days,[])}
    data.services = b.Services()
    data.action = b.load("sol_3").process
    data.price = b.load("sol_4").process
    data.src = SimpleNamespace(universe={SIGNAL:[dict(signal=SIGNAL,security_id=SID,active="1")]})
    data.events = {(SIGNAL,EX):[event]}
    data.closes = {(SIGNAL,EX):[close],(SIGNAL,PAY):[dict(close,**changes["close"],date=PAY)]}
    data.settle = {}
    data.execution = {}
    data.coverage = {(SIGNAL,EX):[dict(identity,event_rows="1",source_observation="REPORTED")],
                     (SIGNAL,PAY):[dict(identity,date=PAY,event_rows="0",source_observation="NO_SOURCE_ROW")]}
    a = dict(identity,**p.SCOPE,scenario=p.SCENARIO,historical_share_usd="0.37",
             nominal_close_usd="90.30",scheduled=PAY,currency="USD",security_class="COMMON",
             terms_row_sha256="e"*64,close_sha256=p.fingerprint(close),event_sha256=p.fingerprint(event))
    def offer(request):
        item = request["original"]
        field = "event" if "event_type" in item else "close"
        return dict(status="OK",**p.SCOPE,key="/".join(p.identity(item)),
                    original_sha256=p.fingerprint(item),assumption_sha256=p.fingerprint(a),changes=changes[field])
    pair = p.propose(path,a,p.sources(data,a),dict(event=offer,close=offer))
    return data,pair


def account(q):
    return dict(model="H",date=PRIOR,cash_micro=10_000_000,unsettled=[],rights=[],
                stock={SID:q} if q else {},marks_cents={SID:9000} if q else {},
                nav_micro=10_000_000+q*90_000_000)


class TestScenario(unittest.TestCase):
    def test_income_and_price(self):
        for path in ("nominal","zero"):
            data,pair = example(path)
            before = deepcopy((data.events,data.closes,pair))
            logs = []
            self.assertEqual(data.session(SIGNAL,EX,account(3),[])["status"],"STOP")
            answer = day.one_day(data,pair,None,account(3),[],logs.append)
            self.assertEqual(answer["status"],"OK",answer.get("issues"))
            end = answer["advance"]["account"]
            self.assertEqual((end["cash_micro"],end["nav_micro"]),(10_000_000,282_010_000))
            self.assertEqual(end["rights"][0]["amount_micro"],1_110_000)
            self.assertEqual(logs[1]["used_price_cents"],9030)
            paid = data.session(SIGNAL,PAY,end,[])
            self.assertEqual(paid["status"],"OK",paid.get("issues"))
            after = paid["advance"]["account"]
            self.assertEqual((after["cash_micro"],after["nav_micro"],after["rights"]),
                             (11_110_000,end["nav_micro"],[]))
            self.assertEqual(before,(data.events,data.closes,pair))

    def test_absent(self):
        data,pair = example("nominal")
        logs = []
        answer = day.one_day(data,pair,None,account(0),[],logs.append)
        self.assertEqual(answer["status"],"OK",answer.get("issues"))
        self.assertFalse(logs[0]["dependent"])
        self.assertEqual(answer,data.session(SIGNAL,EX,account(0),[]))

    def test_refusal(self):
        data,pair = example("nominal")
        for part,key,value in [("event","source_cash_usd","0"),("event","scheduled_date",EX),
                               ("close","admissible_close_usd","90.29"),("close","unit","USD")]:
            altered = deepcopy(pair)
            altered["proposals"][part]["changes"][key] = value
            with self.assertRaises(ValueError):
                day.one_day(data,altered,None,account(3),[],self.fail)
        with self.assertRaisesRegex(ValueError,"LINK"):
            altered = deepcopy(pair)
            altered["proposals"]["close"]["assumption_sha256"] = "0"*64
            day.one_day(data,altered,None,account(3),[],self.fail)
        with self.assertRaisesRegex(ValueError,"SESSION"):
            day.one_day(data,pair,None,account(3),[{}],self.fail)
        with self.assertRaisesRegex(ValueError,"NOT_GRANTED"):
            day.admitted(data,dict(pair["assumption"],security_id="EXTERNAL"),None)


if __name__=="__main__":
    unittest.main()
