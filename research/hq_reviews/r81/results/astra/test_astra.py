"""R81. Проверки программы, сценарных границ и вымышленных запросов"""

from bisect import bisect_right
from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as ad
import report
import run
import synthetic

ROOT = HERE.parents[4]


def alternative(rank, q, mode):
    """Независимая запись тех же операций с явным округлением произведения"""
    a, b, d = q
    v = [max(-1., a-(b-a)/6), a, b, d, d+(d-b)/6]
    p = [0., .05, .50, .95, 1.]
    j = bisect_right(p, rank)-1
    slope = (v[j+1]-v[j])/(p[j+1]-p[j])
    multiple = Q(slope)*Q(rank-p[j])
    term = Q(float(multiple)) if mode == "separate" else multiple
    return float(Q(v[j])+term)


class Frozen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.verify_inputs(ROOT)
        # Любой вызов подготовки задачи на действительной строке нарушает разделение
        with patch.object(ad, "process", side_effect=AssertionError), \
             patch.object(ad.program().kernel.task, "layout", side_effect=AssertionError):
            cls.tables, cls.stats = run.static(ROOT)

    def test_calendar(self):
        windows = ad.schedule()
        self.assertEqual(len(windows), 36)
        for year, day in zip(ad.YEARS, ("2019-01-02", "2020-01-02", "2021-01-04")):
            start = str(int(year)-1)+"-12-31"
            self.assertEqual(windows[year, start]["next_session"], day)
        self.assertEqual(windows["2020", "2020-11-30"]["end"], "2020-12-30")
        self.assertNotIn(("2020", "2020-12-31"), windows)

    def test_reconstruct_and_compare_all_rows(self):
        matrices = {(r["year"], r["signal"], r["model"], r["mode"]): r for r in self.tables["matrices"]}
        pairs = {(r["year"], r["signal"], r["model"], r["scenario"]): r for r in self.tables["multipliers"]}
        self.assertEqual((len(matrices), len(pairs)), (144, 4320))
        for year in ad.YEARS:
            data = json.loads((ROOT/ad.R81/f"shared/signals_{year}.json").read_bytes())
            for t, item in data.items():
                for model, method in (("H", "history"), ("B", "boosted_market")):
                    doc = item[method]["forecast"]
                    params = doc["forecasts"][method]
                    for mode in run.MODES:
                        check = matrices[year, t, model, mode]
                        raw = hashlib.sha256()
                        values = []
                        for k, ranks in enumerate(doc["ranks"], 1):
                            v = [alternative(u, col, mode) for u, col in zip(ranks, params, strict=True)]
                            raw.update(struct.pack("<16d", *v))
                            g = Q(1, 5)+sum(1+Q(x) for x in v)/20
                            self.assertEqual(Q(pairs[year, t, model, k][mode+"_exact"]), g)
                            values.append(g)
                        self.assertEqual(raw.hexdigest(), item[method]["matrix_sha256"][mode])
                        self.assertEqual(raw.hexdigest(), check["sha256"])
                        self.assertEqual(min(values), check["minimum"])
                        self.assertEqual(max(values), check["maximum"])
                        self.assertEqual(values.index(min(values))+1, check["argmin"])
                        self.assertEqual(values.index(max(values))+1, check["argmax"])

    def test_log_domain(self):
        self.assertEqual(run.multiplier([-1.0]*16), Q(1, 5))
        self.assertEqual((self.stats["argmin_changes"], self.stats["argmax_changes"]), (0, 0))
        self.assertEqual(self.stats["exact_agreements"], 259)
        self.assertEqual(self.stats["nonpositive"], 0)
        with localcontext() as ctx:
            ctx.prec = 85
            for r in self.tables["multipliers"]:
                a, b = [D(r[m].numerator)/r[m].denominator for m in run.MODES]
                q = r["log_bound_bp"]
                self.assertLessEqual(abs(a.ln()-b.ln())*10000, D(q.numerator)/q.denominator)
                self.assertLess(q, Q(1704, 10**16))
        row = self.stats["largest_difference"]
        self.assertEqual((row["model"], row["signal"], row["scenario"]), ("H", "2021-10-29", 42))

    def test_isolation_and_replacement(self):
        self.assertEqual((self.stats["isolated"], self.stats["with_later_signals"]), (72, 66))
        changed = [r for r in self.tables["matrices"] if r["replaced"]]
        self.assertEqual(len(changed), 4)
        self.assertEqual({r["signal"] for r in changed}, {"2021-08-31"})

    def test_extrema_and_figure(self):
        for r in self.tables["limits"]:
            raw = [m for m in self.tables["matrices"] if r["period"] in ("ALL", m["year"])
                   and m["mode"] == r["mode"] and m["model"] == r["model"]]
            self.assertEqual(r["tightest"], min(x["maximum"]-x["minimum"] for x in raw))
            self.assertEqual(r["lowest_max"], min(x["maximum"] for x in raw))
            self.assertEqual(r["highest_min"], max(x["minimum"] for x in raw))
            if r["period"] == "ALL":
                self.assertEqual(r["tightest_signal" if r["model"] == "H" else "widest_signal"], "2020-03-31")
        self.assertEqual(report.ru(self.stats["smallest"]["minimum"]), "0,872576")
        doc = ElementTree.fromstring(report.figure(self.tables["matrices"]))
        self.assertEqual(len([s for s in doc.findall(".//{*}line") if s.attrib["stroke-width"] == "5"]), 72)
        for t in {r["signal"] for r in self.tables["matrices"]}:
            self.assertIn(report.day(t), list(doc.itertext()))


class Transfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = ad.program()
        cls.original = dict(cls.old.NEXT)
        with patch("subprocess.Popen", side_effect=AssertionError), patch("os.system", side_effect=AssertionError):
            cls.examples, cls.starts, cls.probes = synthetic.demonstrate(ROOT)

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))/"work"
        self.req = deepcopy(self.examples[0]["request"])

    def test_examples(self):
        self.assertEqual([(r["case"], r["model"]) for r in self.examples], [(1,"H"),(1,"B"),(2,"H"),(2,"B")])
        for r in self.examples:
            self.assertEqual(set(r), {"case", "op", "model", "request", "response"})
            self.assertEqual(r["op"], "stage")
            req, res = r["request"], r["response"]
            self.assertIs(req["synthetic"], True)
            self.assertEqual(list(req["forecast"]["forecasts"]), [self.old.kernel.common.MODELS[r["model"]]])
            self.assertEqual(set(res), {"status", "argv", "cwd", "files"})
            self.assertNotIn(str(ROOT), json.dumps(r))
            self.assertEqual(res["cwd"], ".")
            self.assertEqual(len(res["files"]), 13)
            self.assertEqual(res["argv"][-1], res["files"]["plan.json"])
            self.assertEqual(len(req["holdings"]), 15+r["case"])
            if r["case"] == 2:
                self.assertEqual(req["quotes"][-1]["active"], "0")
                self.assertEqual(req["holdings"][-1]["held_shares"], "10")
                self.assertEqual(Q(req["state"]["nav_usd"]), 222)
                self.assertEqual(Q(req["state"]["rights_usd"]), 2)
                self.assertEqual(Q(req["state"]["settled_usd"]), 100)

    def test_start_guard_for_both_ops(self):
        self.assertEqual(len(self.starts), 6)
        for trial in self.starts:
            self.assertEqual((trial["empty"], trial["balanced_nonempty"]), ("OK", "STOP"))
        initial = [p for p in self.probes if p["test"].endswith("nonempty_initial")]
        self.assertEqual(len(initial), 12)
        self.assertEqual({p["issues"][0]["reason"] for p in initial}, {"initial balance"})
        self.assertEqual(self.old.NEXT, self.original)
        self.assertEqual(len(self.original), 12)

    def test_input_integrity_and_isolation(self):
        self.work.mkdir()
        original = deepcopy(self.req)
        res = ad.process(self.req, self.work)
        self.assertEqual(res, self.examples[0]["response"])
        self.assertEqual(self.req, original)
        plan = json.loads((self.work/"plan.json").read_bytes())
        self.assertEqual(plan["source"]["key"], ["H", "2018-12-31"])
        self.assertEqual(plan["source"]["next_session"], "2019-01-02")
        for name, sha in plan["files"].items():
            self.assertFalse(Path(name).is_absolute())
            self.assertEqual(hashlib.sha256((self.work/name).read_bytes()).hexdigest(), sha)
        self.assertEqual(plan["source"]["matrix_sha256"], self.req["matrix_sha256"])

    def test_refusals(self):
        self.assertEqual(len(self.probes), 82)
        self.assertEqual(sum(r["status"] == "UNKNOWN" for r in self.probes), 4)
        self.assertEqual({r["test"] for r in self.probes if r["status"] == "UNKNOWN"}, {"no_forecast"})
        for probe in self.probes:
            self.assertEqual(set(probe["issues"][0]), {"key", "reason"})
            self.assertNotIn("files", probe)
        self.assertEqual({r["issues"][0]["reason"] for r in self.probes if r["test"]=="no_evidence"},
                         {"NO_EXECUTION"})

    def test_unknown_numeric_and_mixed_forecasts(self):
        for x in (False, float("inf"), float("nan")):
            r = deepcopy(self.req)
            r["forecast"]["ranks"][0][0] = x
            self.assertEqual(ad.process(r, self.work)["status"], "STOP")
        f = self.req["forecast"]["forecasts"]
        f["boosted_market"] = f["history"]
        self.assertEqual(ad.process(self.req, self.work)["status"], "STOP")
        self.assertFalse(self.work.exists())

    def test_missing_held_exit_and_spendable_cash(self):
        r = deepcopy(self.examples[2]["request"])
        r["quotes"].pop()
        self.assertEqual(ad.process(r, self.work)["status"], "STOP")
        r = deepcopy(self.examples[2]["request"])
        r["state"]["settled_usd"] = "102.00"
        self.assertEqual(ad.process(r, self.work)["status"], "STOP")
        self.assertFalse(self.work.exists())

    def test_nonempty_and_linked_work(self):
        self.work.mkdir()
        (self.work/"sentinel").write_bytes(b"keep")
        self.assertEqual(ad.process(self.req, self.work)["status"], "STOP")
        self.assertEqual((self.work/"sentinel").read_bytes(), b"keep")
        link = self.work.parent/"alias"
        link.symlink_to(self.work)
        self.assertEqual(ad.process(self.req, link)["status"], "STOP")
        self.assertEqual(ad.process(self.req)["status"], "STOP")

    def test_modified_staged_input_and_partial_proof(self):
        files = ad.process(self.req, self.work)["files"]
        with (self.work/"input/marks.csv").open("ab") as stream:
            stream.write(b"\n")
        with self.assertRaisesRegex(self.old.kernel.common.Reject, "file digest"):
            self.old.kernel.task.read_task(self.work, files["plan.json"])
        (self.work/"out").mkdir()
        res = ad.process(dict(self.req, op="verify"), self.work)
        self.assertEqual(res["status"], "STOP")
        self.assertEqual(res["issues"][0]["reason"], "missing file")
        self.assertEqual(set(res), {"status", "issues"})

    def test_changed_program_and_calendar(self):
        for path in (ad.OLD+"/program.sha256", ad.SCHEDULE):
            target = self.work/path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT/path).read_bytes()+b"\n")
            with self.assertRaisesRegex(ad.Invalid, "SHA-256"):
                ad.checked(self.work, path, ad.inventory()[path])

    def test_no_solver_import(self):
        package = self.old.kernel.__name__
        self.assertNotIn(package+".search", sys.modules)
        self.assertNotIn(package+".solve", sys.modules)
        self.assertEqual(len(self.old.kernel.common.MODES), 4)


if __name__ == "__main__":
    unittest.main()
