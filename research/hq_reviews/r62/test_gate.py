"""Синтетические задания на передачу команды, без вызова решателя"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import order_gate as g
from joint import SyntheticData


def reseal(ticket, **changes):
    updated = dict(ticket,**changes)
    updated["task_id"] = g.DECISION.digest({k:v for k,v in updated.items() if k not in ("task_id","cwd")})
    return updated


class TestGate(unittest.TestCase):
    def test_grid(self):
        rows = g.schedule()
        for i,slot in enumerate(rows,1):
            self.assertEqual(i,slot["slot"])
            left = [r["model"] for r in rows[i:]]
            self.assertEqual(g.remaining(i),dict(commands=len(left),
                markowitz_searches=4*left.count("M"),kelly_searches=4*(left.count("H")+left.count("B"))))
        for index in (0,True,73):
            with self.assertRaises(ValueError):
                g.remaining(index)

    def test_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp)/"before.json"
            g.persist(file,{"slot":1})
            with self.assertRaises(FileExistsError):
                g.persist(file,{"slot":2})
            self.assertEqual(json.loads(file.read_bytes()),{"slot":1})

    def test_denial(self):
        import authorization as a
        reviewed = "a"*40
        grant = dict(trial=g.TRIAL,decision="ONE_PAIRED_PATH",annual_calls=72,application="PLAN_CLOSE_3",
                     independent="PASS",reviewed=reviewed,protocol=g.digest(a.PROTOCOL),
                     scenario=g.digest(a.SCENARIO),environment=g.digest(g.probe.ENVFILE),
                     schedule=g.LOCK,commands=g.ENGINE)
        a.validate(grant,reviewed)
        for key in grant:
            with self.assertRaises(ValueError):
                a.validate(dict(grant,**{key:"UNKNOWN"}),reviewed)

    def test_no_start(self):
        import authorization as a
        from unittest.mock import patch
        with patch.object(a,"reserve",side_effect=ValueError("DENIED")):
            with self.assertRaisesRegex(ValueError,"DENIED"):
                a.Attempt()
        with patch.object(a,"reserve",return_value="test"), patch.object(g,"Commands") as command:
            attempt = a.Attempt()
            with self.assertRaisesRegex(ValueError,"PATH_SEQUENCE"):
                attempt.begin("zero",None,None)
            controller = attempt.begin("nominal",None,None)
            controller.blocked = True
            controller.count = 36
            with self.assertRaisesRegex(ValueError,"INCOMPLETE"):
                attempt.complete(controller)
            with self.assertRaisesRegex(ValueError,"PATH_SEQUENCE"):
                attempt.begin("zero",None,None)
            controller.blocked = False
            attempt.complete(controller)
            with self.assertRaisesRegex(ValueError,"PATH_SEQUENCE"):
                attempt.begin("nominal",None,None)
            attempt.complete(attempt.begin("zero",None,None))
            with self.assertRaisesRegex(ValueError,"PATH_SEQUENCE"):
                attempt.begin("zero",None,None)
            self.assertEqual(command.call_count,2)

    def test_jobs(self):
        for model in "HBM":
            with self.subTest(model=model), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                data = SyntheticData(model)
                slot = dict(slot=101,path=data.path,model=model,signal=data.job["date"])
                request = dict(op="decision",path=data.path,slot=101,model=model,
                               date=slot["signal"],account=data.packet["account"])
                saved = []
                work = root/"job"
                result = g.DECISION.process(request,data,work,None,saved.append)
                self.assertEqual((result["status"],saved[-1]["phase"]),("STOP","execute"))
                ticket = saved[0]["ticket"]
                self.assertEqual(g.check_ticket(ticket,slot,root),work)
                for code,status in ((0,"OK"),(2,"STOP"),(3,"UNKNOWN"),("TIMEOUT","UNKNOWN")):
                    self.assertEqual(g.receipt(ticket,code)["status"],status)
                for key,value,reason in (("slot",102,"SLOT"),("path","zero","SLOT"),
                    ("date","2020-01-02","SLOT"),("representations",[],"MODES"),
                    ("argv",["solve.py"],"ARGV"),("manifest_sha256","0"*64,"FILES")):
                    with self.assertRaisesRegex(ValueError,reason):
                        g.check_ticket(reseal(ticket,**{key:value}),slot,root)
                with self.assertRaisesRegex(ValueError,"ISOLATION"):
                    g.check_ticket(ticket,slot,root/"other")
                with self.assertRaisesRegex(ValueError,"TICKET"):
                    g.check_ticket(dict(ticket,request_sha256="0"*64),slot,root)
                (work/"solve.py").write_text("raise SystemExit(0)\n",encoding="utf-8")
                with self.assertRaisesRegex(ValueError,"FILES"):
                    g.check_ticket(ticket,slot,root)
                changed = g.inventory(work)
                with self.assertRaisesRegex(ValueError,"PROGRAM"):
                    g.check_ticket(reseal(ticket,files=changed,manifest_sha256=g.DECISION.digest(changed)),
                                   slot,root)


if __name__=="__main__":
    unittest.main()
