"""Синтетические проверки стыков. Никаких новых торговых решений"""
from fractions import Fraction as F
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assemble as a
from postings import ledger, reconstruct

DG, FE, VZ = "CUSIP.256677105", "CUSIP.337932107", "CUSIP.92343V104"


def replace(path, values):
    path.unlink()
    a.write_csv(path, values)


def lookup(data, **match):
    item, = (r for r in data if all(r[k] == v for k,v in match.items()))
    return item


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.outputs = a.assemble(cls.root)
        cls.ref = ledger.reconstruct(cls.root/"sol_2-in")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.account = self.work/"account"
        self.dividends = self.work/"rights"
        shutil.copytree(self.root/"sol_2-in",self.account)
        shutil.copytree(self.root/"terra_b-in",self.dividends)

    def regenerate(self, book, sid, **data):
        path = self.dividends/"rights.csv"
        rights = a.rows(path)
        lookup(rights,model=book,security_id=sid).update(data)
        replace(path,rights)
        self.produce_events()

    def produce_events(self):
        result = a.produce("terra_b",self.dividends,self.work/"events")
        shutil.copyfile(result,self.account/ledger.EVENTS)

    def extension(self):
        return reconstruct(self.account,a.event_evidence(self.dividends,self.account))

    def from_cli(self):
        dest = self.work/"extended"
        a.cli(a.HERE/"assemble.py","--ledger",self.dividends,self.account,"--out",dest)
        return [(r["book"],r["date"],*(F(r[c]) for c in ledger.HEADER[2:]))
                for r in a.rows(dest/ledger.OUTPUT)]

    def test_explicit_zero_position(self):
        for file, extra in (
            ("rights.csv",dict(per_share_usd="0.615",scheduled_date="2020-02-03")),
            ("overnight.csv",dict(previous_close="2020-01-08",held="0"))):
            p = self.dividends/file
            replace(p,a.rows(p)+[dict(model="B",date="2020-01-09",security_id=VZ,**extra)])
        self.produce_events()
        self.assertEqual(len(a.rows(self.account/ledger.EVENTS)),15)
        with self.assertRaisesRegex(ledger.Rejected, "nonpositive_dividend"):
            ledger.reconstruct(self.account)
        self.assertEqual(self.from_cli(),self.ref)

    def test_zero_rate(self):
        self.regenerate("H",DG,per_share_usd="0")
        with self.assertRaisesRegex(ledger.Rejected,"nonpositive_dividend"):
            ledger.reconstruct(self.account)
        for old,new in zip(self.ref,self.extension()):
            loss = F("20.48") if old[0]=="H" and old[1]>="2020-01-06" else 0
            self.assertEqual(old[-1]-new[-1],loss)
            self.assertEqual(old[2]-new[2],loss if old[1]>="2020-01-21" else 0)

    def test_weekend(self):
        self.regenerate("H",DG,scheduled_date="2020-01-11")
        with self.assertRaisesRegex(ledger.Rejected,"event_outside_book_or_calendar"):
            ledger.reconstruct(self.account)
        schedule = a.rows(self.account/ledger.EVENTS)
        self.assertEqual(lookup(schedule,model="H",type=ledger.PAYMENT,security_id=DG)["date"],"2020-01-11")
        result = self.from_cli()
        self.assertEqual(len(result),69)
        for old,new in zip(self.ref,result):
            shift = F("20.48") if old[0]=="H" and "2020-01-13"<=old[1]<"2020-01-21" else 0
            self.assertEqual(new[2]-old[2],shift)
            self.assertEqual(old[4]-new[4],shift)
            self.assertEqual(new[-1],old[-1])

    def test_payment_timing_at_cash_boundary(self):
        # Условное увеличение комиссии создает нехватку ровно одной миллионной до выплаты
        p = self.account/ledger.COST
        items = a.rows(p)
        item = lookup(items,model="H",security_id=FE,execution=ledger.END)
        cash = next(row[2] for row in self.ref if row[:2]==("H",ledger.END))
        item["commission_usd"] = str(F(item["commission_usd"])+cash-F("78.72")+F("0.000001"))
        replace(p,items)
        with self.assertRaisesRegex(ledger.Rejected,"insufficient_settled_cash"):
            self.extension()
        self.regenerate("H",VZ,scheduled_date="2020-02-01")
        result = self.extension()
        self.assertEqual(next(r[2] for r in result if r[:2]==("H",ledger.END)), F("78.719999"))
        self.assertEqual([r for r in result if r[1]<ledger.END],[r for r in self.ref if r[1]<ledger.END])

    def test_zero_without_origin(self):
        p = self.account/ledger.EVENTS
        data = a.rows(p)
        data.append(dict(model="B",date="2020-01-11",security_id=VZ,type=ledger.PAYMENT,
                         origin="2020-01-09",amount_usd="0"))
        replace(p,data)
        with self.assertRaisesRegex(ledger.Rejected,"dividend_without_entitlement"):
            reconstruct(self.account)

    def test_duplicate_payment(self):
        p = self.account/ledger.EVENTS
        data = a.rows(p)
        event = lookup(data,model="H",type=ledger.PAYMENT,security_id=DG)
        replace(p,data+[dict(event,date="2020-01-25")])
        with self.assertRaisesRegex(ledger.Rejected,"dividend_paid_twice"):
            reconstruct(self.account)

    def test_conflicting_zero_payment(self):
        p = self.account/ledger.EVENTS
        data = a.rows(p)
        lookup(data,model="H",type=ledger.PAYMENT,security_id=DG)["amount_usd"] = "0"
        replace(p,data)
        with self.assertRaisesRegex(ledger.Rejected,"dividend_payment_amount_mismatch"):
            reconstruct(self.account)

    def test_combined_missing_event(self):
        p = self.account/ledger.EVENTS
        replace(p,[r for r in a.rows(p) if not (r["model"]=="H" and r["security_id"]==DG)])
        with self.assertRaisesRegex(ValueError,"event coverage"):
            self.from_cli()
        self.assertFalse((self.work/"extended"/ledger.OUTPUT).exists())

    def test_missing_input_is_not_zero(self):
        p = self.dividends/"rights.csv"
        data = a.rows(p)
        lookup(data,model="H",security_id=DG)["per_share_usd"] = ""
        replace(p,data)
        with self.assertRaisesRegex(ValueError,"UNKNOWN"):
            self.produce_events()

    def test_wrong_overnight(self):
        p = self.dividends/"overnight.csv"
        data = a.rows(p)
        lookup(data,model="H",security_id=DG)["held"] = "0"
        replace(p,data)
        self.produce_events()
        with self.assertRaisesRegex(ledger.Rejected,"overnight_position_or_rate_mismatch"):
            self.extension()

    def test_order_consumer(self):
        folder = self.work/"order_in"
        shutil.copytree(self.root/"sol_1-in",folder)
        p = folder/"expected_targets.csv"
        data = a.rows(p)
        lookup(data,model="H",signal=ledger.ORIGIN,security_id=FE)["target_shares"] = "147"
        replace(p,data)
        out = a.produce("sol_1",folder,self.work/"orders")
        old, new = (a.index(path,a.KEY) for path in (self.outputs["sol_1"],out))
        key = "H",ledger.ORIGIN,FE
        self.assertEqual([k for k in old if old[k]!=new[k]],[key])
        self.assertEqual(new[key]["published_control_sent_signed"],"147")

    def test_commission_consumer(self):
        p = self.account/ledger.COST
        data = a.rows(p)
        fee = lookup(data,model="H",security_id=FE,execution=ledger.END)
        fee["commission_usd"] = str(F(fee["commission_usd"])+1)
        replace(p,data)
        fresh = a.produce("sol_2",self.account,self.work/"daily")
        after = a.index(fresh,("book","date"))
        before = a.index(self.outputs["sol_2"],("book","date"))
        key = "H", ledger.END
        self.assertEqual([k for k in before if before[k]!=after[k]],[key])
        for column in ("archive_nav_usd","archive_settled_usd"):
            self.assertEqual(F(before[key][column])-F(after[key][column]),1)

    def test_missing_pair(self):
        for name in (ledger.FILLS,ledger.COST):
            p = self.account/name
            replace(p,[r for r in a.rows(p) if not (r["model"]=="H" and r["security_id"]==FE
                                                    and r["execution"]==ledger.END)])
        a.produce("sol_2",self.account,self.work/"daily")
        with self.assertRaises(ValueError):
            a.cli(a.R20/"role.py","check","sol_2",self.work/"daily")

    def test_explicit_refusal(self):
        folder = self.work/"orders"
        shutil.copytree(self.root/"terra_a-in",folder)
        p = folder/ledger.FILLS
        data = a.rows(p)
        lookup(data,model="H",security_id=FE,execution=ledger.END).update(archived_fill="0",fill_price_usd="")
        replace(p,data)
        fees = a.produce("terra_a",folder,self.work/"fees")
        self.assertEqual(F(lookup(a.rows(fees),model="H",security_id=FE,execution=ledger.END)["commission_usd"]),0)
        shutil.copyfile(fees,self.account/ledger.COST)
        shutil.copyfile(p,self.account/ledger.FILLS)
        result = self.extension()
        self.assertEqual([r for r in result if r[1]<ledger.END],[r for r in self.ref if r[1]<ledger.END])
        self.assertEqual(len(result),69)


if __name__ == "__main__":
    unittest.main(verbosity=2)
