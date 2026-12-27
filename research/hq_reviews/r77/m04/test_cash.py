"""Зависимость от пропуска денежных условий на искусственной строке"""
import sys
import unittest
from pathlib import Path

HQ = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(HQ/"r76/m04"))
from frames_common import missing_cash, module


class Conditions(unittest.TestCase):
    def setUp(self):
        self.sid = "SYNTHETIC_01"
        self.signal,self.day = self.period = ("2019-12-31","2020-01-02")
        self.stock = {self.sid:5}
        self.event = dict(signal=self.signal,date=self.day,security_id=self.sid,
                          event_type="dividends",usability="CONDITIONAL",cash_failure="False",
                          basis_failure="False",source_status="cash_amount_and_payable_supported",
                          cash_per_share_usd="0.5",scheduled_date="")
        self.order = dict(security_id=self.sid,change=-2,limit_cents=10000)
        self.deferred = dict(sale_date=self.day,settlement_t_plus_2="2020-01-06",
                             first_open_strictly_after="UNKNOWN")
        self.issue = dict(key=self.day+"/"+self.sid,reason="MISSING_DIVIDEND_TERMS")

    def evidence(self,issue=None,stock=None,price=10050,rows=None,status="UNKNOWN"):
        notice = dict(status=status,issues=[issue or self.issue])
        return missing_cash(notice,self.period,self.stock if stock is None else stock,[self.order],
                            dict(events=[self.event]),dict(settlement=rows or []),
                            {self.sid:dict(cents=price)})

    def test_right(self):
        service = module("sample_event",HQ/"r58/results/sol_3/adapter.py")
        for field in ("scheduled_date","cash_per_share_usd"):
            self.event.update(scheduled_date="2020-02-13",cash_per_share_usd="0.5")
            self.event[field] = ""
            terms = service.event_terms(self.event)
            self.assertEqual((terms.status,terms.reason),("UNKNOWN",self.issue["reason"]))
            self.assertEqual(self.evidence()["quantity"],5)
            self.assertIsNone(self.evidence(stock={}))
            self.assertIsNone(self.evidence(status="STOP"))
            self.assertIsNone(self.evidence(dict(self.issue,key="2020-01-03/"+self.sid)))
        self.event.update(scheduled_date="2020-02-13",cash_per_share_usd="0.5")
        self.assertIsNone(self.evidence())

    def test_sale(self):
        service = module("sample_cash",HQ/"r58/results/sol_4/adapter.py")
        for rows in ([],[self.deferred]):
            with self.assertRaises(service.MarketIssue) as err:
                service.sale_release(rows[0] if rows else None,self.day,[self.day],0)
            exc = err.exception
            self.assertEqual(exc.status,"UNKNOWN")
            issue = dict(key=exc.key,reason=exc.reason)
            self.assertEqual(self.evidence(issue,rows=rows,price=10000)["quantity"],5)
            self.assertIsNone(self.evidence(issue,rows=rows,price=9999))
            self.assertIsNone(self.evidence(issue,rows=rows,stock={}))
            self.assertIsNone(self.evidence(issue,rows=rows,status="STOP"))
            completed = dict(self.deferred,first_open_strictly_after="2020-01-07")
            self.assertIsNone(self.evidence(issue,rows=[completed]))

    def test_global(self):
        for reason in ("MISSING_SESSION","MISSING_SOURCE","HELD_ISSUE_OUTSIDE_COVERAGE",
                       "RELEASE_WITHOUT_SETTLEMENT","UNRESOLVED_BASIS","WRONG_SOURCE"):
            self.assertIsNone(self.evidence(dict(self.issue,reason=reason)))


if __name__=="__main__":
    unittest.main()
