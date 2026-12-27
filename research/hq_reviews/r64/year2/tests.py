"""Проверки второй версии без решателя и без разрешения на старт"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import annual
from annual import g,b,auth,p,prefix_check
from annual_tests import TestAnnual
import test_gate
from test_scenario import TestScenario
import evidence


class GateV2(test_gate.TestGate):
    def test_denial(self):
        # Вторая версия допуска закрепляет оба протокола и отдельную метку однократности
        reviewed="a"*40
        grant=dict(trial=g.TRIAL,decision="ONE_PAIRED_PATH",annual_calls=72,application="PLAN_CLOSE_3",
                   independent="PASS",reviewed=reviewed,protocol=g.digest(auth.PROTOCOL),
                   scenario=g.digest(auth.SCENARIO),environment=g.digest(g.probe.ENVFILE),
                   schedule=g.LOCK,commands=g.ENGINE,original=g.digest(annual.OLD/"ANNUAL_PROTOCOL.md"),
                   single_use="f"*64)
        auth.validate(grant,reviewed)
        for key in grant:
            with self.assertRaises(ValueError):
                auth.validate(dict(grant,**{key:"UNKNOWN"}),reviewed)


class MixedTests(unittest.TestCase):
    def test_release(self):
        self.assertIs(g.probe.bridge,b)
        self.assertIs(g.DECISION.bridge_module(),b)
        self.assertIs(p.role("sol_2").components().decision.bridge_module(),b)
        self.assertEqual(b.load("astra").HERE,g.KELLY)
        self.assertEqual(g.KELLY,g.HQ/"r63/results/astra")
        self.assertEqual(auth.PROTOCOL,g.HQ/"r64/ANNUAL_V2.md")
        self.assertNotEqual(g.TRIAL,"US_2020_PLAN_CLOSE_3_01")
        self.assertEqual(auth.START.parent,g.HQ/"r64/year2")
        self.assertEqual(auth.DECISION.parent,g.HQ/"r64/year2/annual_runtime")
        self.assertEqual(auth.LATEST.isoformat(),"2026-12-27T21:10:00+00:00")
        old=json.loads((annual.OLD/"annual_runtime/ANNUAL_ADMISSION.json").read_bytes())
        with self.assertRaisesRegex(ValueError,"NOT_GRANTED"):
            auth.validate(old,old["reviewed"])

    def test_only_kelly_changes(self):
        prev=json.loads(g.probe.MANIFEST.read_bytes())["jobs"]
        for model in "HBM":
            actual=g.lock_program(model)
            self.assertEqual(set(actual),set(prev[model]["files"]))
            changed={k for k,v in actual.items() if v and prev[model]["files"][k]!=v}
            if model=="M":
                self.assertEqual(changed,set())
            else:
                self.assertEqual(changed,{"solve.py","kelly/__init__.py","kelly/common.py",
                                          "kelly/proof.py","kelly/search.py"})

    def test_prefix(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"prior"
            evidence.restore(annual.OLD/"annual_record",root)
            folder=root/"nominal"
            report=prefix_check.compare(folder,"2020-04-30")
            self.assertEqual((report["decisions"],report["sessions"]),(12,249))
            journal=folder/"journal.jsonl"
            lines=journal.read_text().splitlines()
            i=next(i for i,line in enumerate(lines) if json.loads(line)["kind"]=="decision")
            damaged=json.loads(lines[i])
            damaged["packet"]["reserve_micro"]+=1
            lines[i]=json.dumps(damaged)
            journal.write_text("\n".join(lines)+"\n")
            with self.assertRaisesRegex(ValueError,"PREFIX/"):
                prefix_check.compare(folder,"2020-04-30")


if __name__=="__main__":
    unittest.main()
