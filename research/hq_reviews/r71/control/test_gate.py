"""Проверки меток без старта и расчета на данных рынка"""
from pathlib import Path
import tempfile
from unittest import TestCase,main
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import gate as g
import control
import report


class Authorization(TestCase):
    def test_limit(self):
        with patch.object(g,"now",return_value=g.CUTOFF):
            with self.assertRaisesRegex(ValueError,"TIME_LIMIT"):
                g.enabled()

    def test_overrun(self):
        before = g.CUTOFF-g.datetime.resolution
        called = []
        with patch.object(g,"now",side_effect=[before,g.CUTOFF]):
            with self.assertRaisesRegex(ValueError,"TIME_LIMIT"):
                control.timed(called.append)("inputs")
        with patch.object(g,"now",return_value=g.CUTOFF):
            with self.assertRaisesRegex(ValueError,"TIME_LIMIT"):
                control.timed(called.append)("rights")
            with tempfile.TemporaryFile() as f:
                for kind in ("decision","session"):
                    with self.assertRaisesRegex(ValueError,"TIME_LIMIT"):
                        control.persist(f,{"kind":kind})
                control.persist(f,{"kind":"stop"})
                f.seek(0)
                self.assertEqual(f.read(),g.canonical({"kind":"stop"}))
        self.assertEqual(called,["inputs"])

    def test_manifest(self):
        self.assertEqual(g.MANIFEST.read_bytes(),g.canonical(g.program()))
        self.assertEqual(len(g.sources()),len(set(g.sources())))
        self.assertEqual(g.ANNUAL,(("nominal","C"), ("nominal","E"), ("zero","C"), ("zero","E")))
        self.assertEqual(g.program()["decisions"],12*len(g.ANNUAL))
        self.assertEqual(g.program()["transitions"],252*len(g.ANNUAL))

    def test_exclusive(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/"start"
            g.save(file,{"trial":"A"})
            with self.assertRaises(FileExistsError):
                g.save(file,{"trial":"B"})
            self.assertEqual(g.read(file),{"trial":"A"})

    def test_failed_publication(self):
        # Две копии с одинаковым содержимым. Метка старта за пределами обеих
        with tempfile.TemporaryDirectory() as folder:
            shared = Path(folder).resolve()/"hq_us_poll"
            shared.mkdir()
            first,other = (shared.parent/tag/"repo" for tag in ("first","next"))
            for root in (first,other):
                (root/".git").mkdir(parents=True)
            with patch.object(g,"WORKSPACE",g.identity(first/".git",shared)):
                local = g.marker(first,first/".git")
                self.assertEqual(local,shared/g.TRIAL)
                g.consume(local,{"trial":"SYNTHETIC"})
                with self.assertRaisesRegex(ValueError,"CONSUMED_LOCAL"):
                    g.marker(first,first/".git")
                with self.assertRaisesRegex(ValueError,"WRONG_WORKSPACE"):
                    g.marker(other,other/".git")
                with self.assertRaises(FileExistsError):
                    g.consume(local,{"trial":"AGAIN"})
                self.assertEqual(g.read(local),{"trial":"SYNTHETIC"})

    def test_journal_bytes(self):
        import gzip
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/"trial.jsonl"
            sample = [{"model":"C","n":1}]
            raw = g.canonical(sample[0])
            file.write_bytes(raw)
            self.assertEqual(control.unpack(file),sample)
            packed = file.with_suffix(".jsonl.gz")
            packed.write_bytes(gzip.compress(raw))
            with self.assertRaisesRegex(ValueError,"COPY_"):
                control.unpack(file)
            file.unlink()
            self.assertEqual(control.unpack(file),sample)
            for changed in (b" "+raw, raw.rstrip(), b'{"model":"E","model":"C","n":1}\n'):
                packed.write_bytes(gzip.compress(changed))
                with self.assertRaisesRegex(ValueError,"BYTES_"):
                    control.unpack(file)

    def test_remote_and_grant(self):
        with tempfile.TemporaryDirectory() as folder:
            parent,head = "e"*40,"f"*40
            label = Path(folder)/"approval"
            allowed = g.admission(parent)
            def remote(*args):
                return {
                    ("symbolic-ref","HEAD"):g.REF, ("status","--porcelain"):"",
                    ("rev-parse","--is-shallow-repository"):"false",
                    ("log","-1","--format=%H","--full-history","HEAD","--","START.json"):"",
                    ("rev-parse","HEAD"):head, ("show","-s","--format=%P",head):parent,
                    ("diff","--name-only",parent,head):"approval",
                    ("ls-remote",g.REMOTE,g.REF):parent+" "+g.REF,
                }[args]
            with (patch.object(g,"git",side_effect=remote),patch.object(g,"APPROVAL",label),
                  patch.object(g,"rel",side_effect=lambda p:p.name),patch.object(g,"validate"),patch.object(g,"place"),
                  patch.object(g,"RECORD",Path(folder)/"record"),patch.object(g,"START",Path(folder)/"START.json"),
                  patch.object(g,"now",return_value=g.CUTOFF-g.datetime.resolution)):
                for key,value in (("reviewed","a"*40),("attempts",2),("decisions",49),
                                  ("status","NOT_GRANTED"),("protocol","wrong")):
                    label.write_bytes(g.canonical({**allowed,key:value}))
                    with self.assertRaisesRegex(ValueError,"APPROVAL"):
                        g.check()
                label.write_bytes(g.canonical(allowed))
                with self.assertRaisesRegex(ValueError,"REMOTE"):
                    g.check()
                g.START.touch()
                with self.assertRaisesRegex(ValueError,"CONSUMED"):
                    g.check()


class Arithmetic(TestCase):
    def test_zero_and_positive_synthetic(self):
        # Опубликованные вымышленные строки без вызовов решения
        import json
        for model in "CE":
            source = g.HQ/f"r69/results/sol_2/output/journal_{model}.jsonl"
            rows = [json.loads(r) for r in source.read_bytes().splitlines()]
            self.assertTrue(all(k.startswith("SYN.") for k in rows[0]["packet"]["targets"]))
            days,batches,links = report.accounts(model,rows)
            calendar = [d["date"] for d in days]
            result = report.summarize(model,days,calendar)
            self.assertEqual(len(batches),12)
            self.assertEqual(len(links),3)
            self.assertEqual(result["end_nav_micro"],report.CAPITAL if model=="C" else 100301133984)
            self.assertEqual(result["turnover_micro"]==0,model=="C")
            self.assertEqual(result["end_nav_usd"],"100000.000000" if model=="C" else "100301.133984")
            self.assertEqual(result["cost_usd"],report.usd(result["cost_micro"]))
            with self.assertRaises(ValueError):
                report.summarize(model,days[:7]+days[8:],calendar)
            days[10]["cash_micro"] -= 1
            with self.assertRaises(ValueError):
                report.summarize(model,days,calendar)


if __name__=="__main__":
    main()
