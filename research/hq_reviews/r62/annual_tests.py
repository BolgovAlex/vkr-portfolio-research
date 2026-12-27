"""Вымышленные книги, отказ и целостность выпуска. Нет вызовов команд поиска"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import annual
import audit_annual as audit
import evidence
from annual import p,g,auth


class TestAnnual(unittest.TestCase):
    def test_artificial_year(self):
        ledger = p.role("sol_2")
        example = ledger.load_component("annual_examples",p.SOURCE/"results/sol_2/synthetic_test.py",
                                        {"adapter":ledger})
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            work = root/"test"
            work.mkdir()
            for path in ("nominal","zero"):
                out = work/path
                s,_,_ = example.simulate(out,path)
                self.assertEqual(s["status"],"OK")
                g.persist(work/(path+"_result.json"),s)
                g.persist(work/(path+"_boundary.json"),{"last_common":s["last_common"]})
                self.assertEqual(audit.accounts(out,path,example.slots(path),ledger),
                                 {"decision":36,"session":756})
            annual.finish(work,dict(status="STOP",scope="SYNTHETIC_ONLY"))
            packed = root/"published"
            evidence.pack(work,packed)
            self.assertEqual(audit.read(work/"attempt.json")["last_common"],
                             {"nominal":example.END,"zero":example.END})
            # Изолируем только происхождение, вызовы и рыночные условия вымышленного прохода
            with patch.object(audit,"ancestry"),patch.object(audit,"commands",return_value=0), \
                    patch.object(g,"schedule",return_value=example.slots("nominal")+example.slots("zero")), \
                    patch.object(annual,"dependencies",return_value={"last_common":example.END}):
                audit.audit(packed)
            evidence.restore(packed,root/"decoded")
            for path in ("nominal","zero"):
                out = root/"decoded"/path
                self.assertEqual(audit.accounts(out,path,example.slots(path),ledger),
                                 {"decision":36,"session":756})
            self.assertTrue(ledger.compare_paths(root/"decoded/nominal",root/"decoded/zero")["equal"])
            log = root/"decoded/nominal/journal.jsonl"
            lines = log.read_text().splitlines()
            for i,line in enumerate(lines):
                sample = json.loads(line)
                if sample["kind"]=="session":
                    sample["response"]["advance"]["account"]["nav_micro"] += 1
                    lines[i] = json.dumps(sample)
                    break
            log.write_text("\n".join(lines)+"\n")
            with self.assertRaises(ledger.components().walk.Failure):
                audit.accounts(log.parent,"nominal",example.slots("nominal"),ledger)

    def test_pilot_difference(self):
        ledger = p.role("sol_2")
        report = annual.pilot_report(annual.PILOT,ledger)
        annual.confirm_pilot(report)
        self.assertEqual(report["january"]["matched_rows"],266)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for model in "HBM":
                (root/model).mkdir()
                for name in ledger.components().journal.HEADERS:
                    ref = annual.PILOT/model/(name+".csv")
                    output = root/model/ref.name
                    output.write_bytes(ref.read_bytes())
            source = root/"H/daily.csv"
            rows = source.read_text().splitlines()
            rows[-1] = rows[-1].rsplit(",",1)[0]+",0"
            source.write_text("\n".join(rows)+"\n")
            report = annual.pilot_report(root,ledger)
            self.assertEqual(report["january"]["status"],"OK")
            self.assertEqual(report["pilot"]["matched_daily_through"],"2020-01-31")
            self.assertEqual(report["pilot"]["first_difference"]["field"],"archive_nav_usd")
            g.persist(root/"early.json",report)
            with self.assertRaisesRegex(ValueError,"2020-02-03"):
                annual.confirm_pilot(audit.read(root/"early.json"))

    def test_dependency(self):
        import test_scenario as demo
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            data,offer = demo.example("nominal")
            journal = []
            def store(record):
                g.persist(directory/annual.event_file(record),record)
            for model,q in zip("HBM",(0,3,0)):
                before = dict(demo.account(q),model=model)
                reply = demo.day.one_day(data,offer,None,before,[],store)
                journal.append(dict(kind="session",model=model,date=demo.EX,path=data.path,
                       request=dict(signal=demo.SIGNAL,orders=[],account=before),response=reply))
            def report(end):
                return annual.boundary(data.path,data.days,[offer],journal,directory,end)
            prefix = report(demo.PRIOR)
            self.assertIsNone(prefix["first_dependency"])
            self.assertEqual(prefix["last_without_extra_terms"],demo.PRIOR)
            summary = report(demo.PAY)
            self.assertEqual(summary["checked"],3)
            self.assertEqual(summary["first_dependency"],demo.EX)
            self.assertEqual(summary["last_without_extra_terms"],demo.PRIOR)
            self.assertEqual([(r["model"],r["claim_micro"]) for r in summary["uses"]],[("B",1110000)])
            f = next(directory.glob("B*result.json"))
            record = json.loads(f.read_bytes())
            f.write_text(json.dumps(dict(record,dependent=False)))
            with self.assertRaisesRegex(ValueError,"EVENT_LOG"):
                report(demo.PAY)
            f.unlink()
            with self.assertRaisesRegex(ValueError,"EVENT_LOG"):
                report(demo.PAY)
            with self.assertRaisesRegex(ValueError,"ZERO_CONTROL"):
                annual.paired_checks(directory,dict(status="OK",equal=False,files_compared=12))

    def test_clock_and_gate(self):
        class Expired:
            @staticmethod
            def now(zone):
                return g.LIMIT
        with TemporaryDirectory() as tmp, patch.object(auth,"gate",return_value="test"), \
                patch.object(auth,"datetime",Expired), patch.object(auth,"START",Path(tmp)/"test"), \
                patch.object(auth,"git",side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,"TOO_LATE"):
                auth.reserve()
            self.assertFalse(auth.START.exists())

    def test_lost_start(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            proof = work/(g.TRIAL+".once")
            proof.write_bytes(b"s"*32)
            grant = work/"grant"
            g.persist(grant,dict(single_use=g.digest(proof)))
            start = work/"first"
            def git(*args):
                if args[0]=="push":
                    raise OSError("OFFLINE")
                return {"rev-parse":str(work),"show":"parent","diff":"start"}.get(args[0],"")
            with patch.object(auth,"gate",return_value="parent"),patch.object(auth,"git",git), \
                    patch.object(auth,"rel",return_value="start"),patch.object(auth,"DECISION",grant), \
                    patch.object(auth,"datetime") as clock:
                clock.now.return_value = auth.LATEST
                with patch.object(auth,"START",start),self.assertRaisesRegex(OSError,"OFFLINE"):
                    auth.reserve()
                self.assertTrue(start.exists())
                self.assertFalse(proof.exists())
                with patch.object(auth,"START",work/"other"),self.assertRaisesRegex(ValueError,"CONSUMED"):
                    auth.reserve()
                self.assertFalse((work/"other").exists())

    def test_clock_after_write(self):
        with TemporaryDirectory() as tmp:
            obj = g.Commands.__new__(g.Commands)
            obj.blocked,obj.grid,obj.count = False,[dict(slot=1)],0
            obj.workspace = obj.record = Path(tmp)
            ticket = dict(slot=1,model="H",path="nominal",date="2019-12-31",argv=[])
            ticket.update({k:ticket.get(k,"") for k in g.DECISION.RECEIPT_FIELDS})
            with patch.object(g,"check_ticket",return_value=obj.workspace),patch.object(g,"datetime") as clock, \
                    patch.object(g.sp,"run",side_effect=AssertionError):
                clock.now.side_effect = [auth.LATEST,g.LIMIT]
                answer = obj(ticket)
            self.assertEqual(answer["status"],"STOP")
            self.assertTrue(obj.blocked)
            self.assertEqual(obj.count,1)
            self.assertEqual(audit.read(obj.record/"01/exit.json")["code"],"CLOCK")

    def test_program_receipt(self):
        self.assertEqual([x["slot"] for x in g.schedule()],list(range(1,73)))
        for model in "HBM":
            self.assertIn("solve.py",g.lock_program(model))
        with patch.object(g,"LOCK","0"*64):
            with self.assertRaisesRegex(ValueError,"GRID_VERSION"):
                g.schedule()
        with patch.object(g,"ENGINE","0"*64):
            with self.assertRaisesRegex(ValueError,"COMMAND_VERSION"):
                g.lock_program("H")

    def test_archive(self):
        evidence.test()


if __name__=="__main__":
    unittest.main()
