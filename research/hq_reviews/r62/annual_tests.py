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
            g.persist(work/"attempt.json",{"status":"STOP","scope":"SYNTHETIC_ONLY"})
            for path in ("nominal","zero"):
                out = work/path
                s,_,_ = example.simulate(out,path)
                self.assertEqual(s["status"],"OK")
                self.assertEqual(audit.accounts(out,path,example.slots(path),ledger),
                                 {"decision":36,"session":756})
            packed = root/"published"
            evidence.pack(work,packed)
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
