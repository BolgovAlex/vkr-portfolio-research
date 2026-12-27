"""Проверки третьей версии без решателя и без разрешения на старт"""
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
import audit


class GateV3(test_gate.TestGate):
    def test_denial(self):
        # Третья версия допуска закрепляет оба протокола и отдельную метку однократности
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


class JointTests(unittest.TestCase):
    def test_release(self):
        self.assertIs(g.probe.bridge,b)
        self.assertIs(g.DECISION.bridge_module(),b)
        self.assertIs(p.role("sol_2").components().decision.bridge_module(),b)
        self.assertEqual(b.load("astra").HERE,g.KELLY)
        self.assertEqual(g.KELLY,g.HQ/"r66/results/astra")
        self.assertEqual(auth.PROTOCOL,g.HQ/"r67/ANNUAL_V3.md")
        self.assertNotEqual(g.TRIAL,"US_2020_PLAN_CLOSE_3_01")
        self.assertEqual(auth.START.parent,g.HQ/"r67/year3")
        self.assertEqual(auth.DECISION.parent,g.HQ/"r67/year3/annual_runtime")
        self.assertEqual(auth.LATEST.isoformat(),"2026-12-27T21:10:00+00:00")
        old=json.loads((annual.OLD/"annual_runtime/ANNUAL_ADMISSION.json").read_bytes())
        with self.assertRaisesRegex(ValueError,"NOT_GRANTED"):
            auth.validate(old,old["reviewed"])

    def test_only_kelly_changes(self):
        prev=json.loads((g.HQ/"r64/year2/program.json").read_bytes())["jobs"]
        old=json.loads((g.HQ/"r64/year2/annual_runtime/ANNUAL_ADMISSION.json").read_bytes())
        with self.assertRaisesRegex(ValueError,"NOT_GRANTED"):
            auth.validate(old,old["reviewed"])
        for model in "HBM":
            actual=g.lock_program(model)
            self.assertEqual(set(actual),set(prev[model]["files"]) | (set() if model=="M" else {"kelly/geometry.py"}))
            changed={k for k,v in actual.items() if prev[model]["files"].get(k)!=v}
            if model=="M":
                self.assertEqual(changed,set())
            else:
                self.assertEqual(changed,{'kelly/__init__.py', 'kelly/common.py', 'kelly/geometry.py', 'kelly/proof.py', 'kelly/search.py', 'kelly/task.py', 'solve.py'})

    def test_strict_turnover(self):
        from fractions import Fraction
        from hashlib import sha256

        examples = json.loads((g.KELLY/"output/analytical.json").read_bytes())
        req = dict(op="verify", model="B", date="2020-03-31")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work/"out").mkdir()
            def store_case(rows):
                hashes = {}
                for name, field in (("candidate", "analytical_claim"), ("proof", "continuous")):
                    key = "out/"+name+".json"
                    data = json.dumps([r[field] for r in rows]).encode()
                    (work/key).write_bytes(data)
                    hashes[key] = sha256(data).hexdigest()
                return g.checked_kelly(lambda *_: dict(status="OK", evidence=hashes))

            # Здесь проверяем только условие оборота после проверки доказательства
            self.assertEqual(len(examples), 5)
            for rows in examples.values():
                self.assertEqual(store_case(rows)(req, work)["status"], "OK")
            rows = examples["mixed"]
            point = rows[0]["analytical_claim"]
            d = point["auxiliary"]
            start = list(map(Fraction, d))
            delta = abs(Fraction(point["primal"][7])-Fraction(rows[0]["continuous"]["c"][7]))
            self.assertEqual(delta, Fraction(1, 64))
            from decimal import Decimal, localcontext
            old = b.load("astra").kernel.verify.claimed_point
            positions = list(map(Fraction, rows[0]["continuous"]["c"]))
            exited = Fraction(rows[0]["continuous"]["e"])
            for bad in (Decimal("1e-21"), Decimal("0.015625")):
                with localcontext() as ctx:
                    ctx.prec = 100
                    d[7] = str(bad)
                    d[0] = str(Decimal(start[0].numerator)/Decimal(start[0].denominator)
                               + Decimal(start[7].numerator)/Decimal(start[7].denominator) - bad)
                self.assertEqual(sum(map(Fraction, d)), sum(start))
                old(("mixed", "separate", "exact"), point, positions, exited)
                reject = store_case(rows)
                result = reject(req, work)
                self.assertEqual(result["status"], "STOP")
                self.assertIn("separate/exact/TURNOVER/7", result["issues"][0]["reason"])
            (work/"out/proof.json").write_bytes(b"[]")
            self.assertIn("out/proof.json", reject(req, work)["issues"][0]["reason"])
            for status in ("STOP", "UNKNOWN"):
                self.assertEqual(g.checked_kelly(lambda *_: dict(status=status))(req, work),
                                 dict(status=status))

    def test_decision_at_boundary(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"second"
            evidence.restore(g.HQ/"r64/year2/record",root)
            folder=root/"nominal"
            report=prefix_check.compare(folder,"2020-04-30")
            self.assertEqual((report["decisions"],report["sessions"]),(13,249))
            journal=folder/"journal.jsonl"
            lines=journal.read_text().splitlines()
            index=next(i for i,line in enumerate(lines) if
                       json.loads(line)["kind"]=="decision" and json.loads(line)["date"]=="2020-04-30")
            row=json.loads(lines[index])
            row["packet"]["reserve_micro"]+=1
            lines[index]=json.dumps(row)
            journal.write_text("\n".join(lines)+"\n")
            bad=prefix_check.compare(folder,"2020-04-30")
            self.assertEqual((bad["status"],bad["index"]),("STOP",262))
            self.assertNotEqual(bad["expected"],bad["actual"])
            lines.pop(index)
            journal.write_text("\n".join(lines)+"\n")
            missing=prefix_check.compare(folder,"2020-05-01")
            self.assertEqual((missing["status"],missing["actual"]),("STOP",None))

    def test_partial_day(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"prior"
            evidence.restore(g.HQ/"r64/year2/record",root)
            folder=root/"nominal"
            journal=folder/"journal.jsonl"
            lines=journal.read_text().splitlines()
            day="2020-03-31"
            def through(date,kind,model):
                for i,line in enumerate(lines):
                    item=json.loads(line)
                    if (item["date"],item["kind"],item["model"])==(date,kind,model):
                        return lines[:i+1]
                raise AssertionError("event not found")
            def report(part):
                journal.write_text("\n".join(part)+"\n")
                return prefix_check.compare(folder,day)
            for i,model in enumerate("HBM",10):
                part=through(day,"decision",model)
                correct=report(part)
                self.assertEqual((correct["decisions"],correct["matched_close"]),(i,day))
                row=json.loads(part[-1])
                row["packet"]["reserve_micro"]+=1
                changed=report(part[:-1]+[json.dumps(row)])
                self.assertEqual((changed["status"],changed["first_mismatch"],changed["matched_close"]),
                                 ("STOP",day,day))
                self.assertEqual(report(part[:-1])["status"],"STOP")
            partial=through("2020-04-01","session","H")
            self.assertEqual(report(partial)["status"],"OK")
            row=json.loads(partial[-1])
            row["response"]["advance"]["account"]["cash_micro"]+=1
            changed=report(partial[:-1]+[json.dumps(row)])
            self.assertEqual((changed["first_mismatch"],changed["matched_close"]),("2020-04-01",day))
            same=through(day,"session","B")
            self.assertEqual(report(same)["matched_close"],"2020-03-30")

    def test_unconfirmed_start(self):
        from unittest.mock import patch
        with TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            release=base/"grant"
            marker=base/"local"
            folder=base/"results"
            g.persist(release,dict(manifest=g.digest(g.HERE/"annual_inputs.json"),trial=g.TRIAL,
                decision="ONE_PAIRED_PATH",annual_calls=72,application="PLAN_CLOSE_3",
                independent="PASS",reviewed="a"*40,protocol=g.digest(auth.PROTOCOL),
                scenario=g.digest(auth.SCENARIO),environment=g.digest(g.probe.ENVFILE),
                schedule=g.LOCK,commands=g.ENGINE,original=g.digest(annual.OLD/"ANNUAL_PROTOCOL.md"),
                single_use="f"*64))
            def lost():
                g.persist(marker,dict(trial=g.TRIAL))
                raise OSError("OFFLINE")
            with patch.object(auth,"DECISION",release), patch.object(auth,"START",marker), \
                    patch.object(auth,"reserve",side_effect=lost), patch.object(annual,"movement") as run:
                with self.assertRaisesRegex(OSError,"OFFLINE"):
                    annual.execute(folder)
                run.assert_not_called()
            receipt=json.loads((folder/"attempt.json").read_bytes())
            self.assertEqual((receipt["start"],receipt["commands"],receipt["status"]),(None,0,"STOP"))
            self.assertEqual(receipt["blocked"],dict(kind="OSError",detail="OFFLINE"))
            self.assertEqual(receipt["unconfirmed_start"],dict(local_marker=True,retry=False,
                             approval=g.digest(release),
                             unused=dict(commands=72,kelly_searches=192,markowitz_searches=96)))
            with patch.object(auth,"DECISION",release), patch.object(auth,"START",marker):
                pack=base/"record"
                evidence.pack(folder,pack)
                audit.audit(pack)
                for key,value in (("commands",1),("status","OK"),("last_common",{"nominal":"2019-12-31"})):
                    (folder/"attempt.json").write_text(json.dumps(dict(receipt,**{key:value})))
                    evidence.pack(folder,base/key)
                    with self.assertRaisesRegex(ValueError,"START_STOP"):
                        audit.audit(base/key)
                (folder/"attempt.json").write_text(json.dumps(receipt))
                (folder/"nominal_result.json").write_text("{}")
                evidence.pack(folder,base/"extra")
                with self.assertRaisesRegex(ValueError,"START_EXTRA"):
                    audit.audit(base/"extra")
                (folder/"nominal_result.json").unlink()
                marker.unlink()
                receipt["unconfirmed_start"]["local_marker"]=False
                (folder/"attempt.json").write_text(json.dumps(receipt))
                evidence.pack(folder,base/"missing")
                audit.audit(base/"missing")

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
            bad=prefix_check.compare(folder,"2020-04-30")
            self.assertEqual((bad["status"],bad["index"]),("STOP",1))
            self.assertNotEqual(bad["expected"],bad["actual"])

    def test_prefix_stop(self):
        item=["2020-01-02/session/M","abc"]
        for left,right in (([item],[]),([],[item]),([item],[[item[0],"def"]])):
            fail=prefix_check.summarize(left,right,"2020-01-02")
            code=prefix_check.failure("nominal",fail)
            self.assertTrue(code.startswith("PREFIX/nominal/1/"))
            result=dict(status="STOP",blocked=dict(kind="ValueError",detail=code),
                        last_common={"nominal":"2020-01-02"})
            errors=[("nominal",code)]
            audit.prefix_status(result,errors)
            for record,reason in ((dict(result,status="OK"),errors),(result,[]),
                                  (result,[("nominal",code+"X")]),
                                  (dict(result,last_common={"nominal":"2020-01-02","zero":None}),errors)):
                with self.assertRaisesRegex(ValueError,"PREFIX"):
                    audit.prefix_status(record,reason)

    def test_journal_exports(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"prior"
            evidence.restore(annual.OLD/"annual_record",root)
            folder=root/"nominal"
            result=json.loads((root/"nominal_result.json").read_bytes())
            audit.exports(folder,"nominal",result)
            for name in ("settlement.json","packets.json","rights.json","M/daily.csv"):
                file=folder/name
                old=file.read_bytes()
                file.write_bytes(b"[]")
                with self.assertRaisesRegex(ValueError,"EXPORT/"):
                    audit.exports(folder,"nominal",result)
                file.write_bytes(old)


if __name__=="__main__":
    unittest.main()
