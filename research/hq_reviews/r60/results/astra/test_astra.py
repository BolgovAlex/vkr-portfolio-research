"""Авторские проверки без исполнения команд поиска"""
import csv
import sys
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run
import checks
import design


def table(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.pins(ROOT)
        cls.api = run.adapter(ROOT)
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.out = Path(cls.temp.name) / "out"
        run.main(ROOT, cls.out)

    def test_requests_without_answers(self):
        for model in "HB":
            r = run.read(self.out / (model+".json"))
            self.assertEqual(set(r), set(self.api.kernel.task.REQUEST))
            self.assertEqual(r["date"], "2019-12-31")
            doc = r["forecast"]
            self.assertEqual(list(doc["forecasts"]), [design.METHODS[model]])
            self.assertTrue(all(name.startswith("FICT."+model+".") for name in doc["ids"]))
            self.assertEqual((len(r["quotes"]), len(r["holdings"]), len(doc["ranks"])), (16, 16, 60))
            self.assertEqual(len(set(r["matrix_sha256"].values())), 2)
            for col in zip(*doc["ranks"]):
                self.assertEqual(sorted(col), [(k+.5)/60 for k in range(60)])
            self.assertEqual(set(run.read(self.out / (model+"_expected.json"))), {"targets"})

    def test_analytic_lots_all_modes(self):
        lots = table(self.out / "lots.csv")
        self.assertEqual(len(lots), 128)
        for model in "HB":
            targets = run.read(self.out / (model+"_expected.json"))["targets"]
            for interp, current in design.MODES:
                rows = [r for r in lots if (r["model"], r["interp"], r["current"]) == (model, interp, current)]
                old = (Q(3, 100) if current == "exact" else Q(.03)) if model == "H" else Q(0)
                A = (1 + Q(3, 10000)*old)*Q(12500, 12503)
                x = [Q(t["x"]) for t in rows]
                self.assertEqual(sum(x), Q(4, 5)*A)
                self.assertEqual(1-Q(3, 10000)*sum(abs(v-Q(t["c"])) for t, v in zip(rows, x)), A)
                self.assertEqual(x.count(A/10), 7 if model == "H" else 8)
                for row in rows:
                    n = Q(row["continuous"])
                    result = targets[row["security_id"]]
                    self.assertIs(type(result["shares"]), int)
                    self.assertEqual(n, Q(row["x"])*100000/Q(row["price"]))
                    if row["security_id"] == "FICT.H.08":
                        self.assertEqual(result, {"rule": "HOLD", "shares": 30})
                        self.assertEqual(30-n, Q(0) if current == "exact" else Q(5, 2**52))
                    else:
                        self.assertEqual(result, {"rule": "CELL", "shares": n.numerator//n.denominator})
                        self.assertEqual(Q(row["distance_up"])+Q(row["distance_down"]), 1)
                        if row["security_id"] in ("FICT.H.09", "FICT.B.01"):
                            self.assertTrue(Q("29.999") < n < 30 and result["shares"] == 29)

    def test_margins_and_rank(self):
        data = table(self.out / "conditions.csv")
        self.assertEqual(len({(r["model"], r["interp"], r["current"]) for r in data}), 8)
        for entry in data:
            self.assertEqual(entry["affine_rank"], "16")
            self.assertEqual(entry["sum_slack"], "0")
            for name in ("diagonal_margin", "lambda", "h", "zero_dual_min", "cap_dual_min",
                         "positive_cell_gap", "min_nonbinding_slack", "gain_min",
                         "hold_margin" if entry["model"] == "H" else "dual_window_width"):
                self.assertGreater(Q(entry[name+"_lo"]), 0)
        rows, _ = design.matrix(design.request("B")["forecast"], "once")
        rows[1] = rows[0]
        with self.assertRaisesRegex(ValueError, "diagonal dominance"):
            checks.rank_margin([[Q(x) for x in row] for row in rows])

    def test_single_share_change_both_directions(self):
        mutations = table(self.out / "one_share.csv")
        self.assertEqual(len(mutations), 49)
        self.assertEqual(len({(r["security_id"], r["delta"]) for r in mutations}), 49)
        for model in "HB":
            ref = run.read(self.out / (model+"_expected.json"))["targets"]
            for row in (r for r in mutations if r["model"] == model):
                sid = row["security_id"]
                self.assertEqual(abs(int(row["submitted"])-ref[sid]["shares"]), 1)
                other = deepcopy(ref)
                other[sid]["shares"] = int(row["submitted"])
                with self.assertRaisesRegex(ValueError, sid):
                    checks.compare(other, ref)
            changed = deepcopy(ref)
            changed[next(iter(changed))]["shares"] = True
            with self.assertRaises(ValueError):
                checks.compare(changed, ref)
        h = run.read(self.out / "H_expected.json")["targets"]
        altered = deepcopy(h)
        altered["FICT.H.08"]["rule"] = "CELL"
        with self.assertRaises(ValueError):
            checks.compare(altered, h)

    def test_hold_margin_and_cell_boundary(self):
        K = self.api.kernel
        values = {m: (Q(3, 100) if m[1] == "exact" else Q(.03)) for m in design.MODES}
        records: dict = {m: dict(face="hold", bounds=[v, v], hold_margin=Q(1, 10000))
                         for m, v in values.items()}
        def cell():
            return K.proof.cell(("FICT",), 30, Q(100), Q(100000), records)
        self.assertEqual(cell(), ("HOLD", 30))
        records[design.MODES[-1]]["hold_margin"] = 0
        with self.assertRaises(K.common.Reject):
            cell()
        for row in records.values():
            row.update(face="buy", bounds=[Q(3, 100)-Q(1, 10**30)]*2)
        self.assertEqual(cell(), ("CELL", 29))
        records[design.MODES[-1]]["bounds"][1] = Q(3, 100)
        with self.assertRaises(K.common.Reject):
            cell()

    def test_stage_and_date_boundary(self):
        pack = run.read(self.out / "packing.json")
        self.assertEqual(pack["H"]["stage"], dict(status="STOP", issues=[
            dict(key="H/2019-12-31", reason="initial balance")]))
        self.assertEqual(pack["H"]["inventory"], "NOT_CREATED")
        for label in ("B", "H_date_control"):
            self.assertEqual(pack[label]["stage"]["status"], "OK")
            self.assertEqual(pack[label]["inventory"], "PASS")
            self.assertEqual(pack[label]["verify"]["status"], "STOP")
            self.assertEqual(pack[label]["verify"]["issues"][0]["reason"], "NO_EXECUTION")
            self.assertEqual(len(pack[label]["stage"]["files"]), 12)
        original = design.request("H")
        control = design.date_control(original)
        self.assertEqual(original, run.read(self.out / "H.json"))
        self.assertEqual(original["matrix_sha256"], control["matrix_sha256"])
        def strip_dates(x):
            if isinstance(x, dict):
                return {k: strip_dates(v) for k, v in x.items()
                        if k not in ("date", "signal", "next_session", "signal_at_utc")}
            if isinstance(x, list):
                return [strip_dates(v) for v in x]
            return x
        self.assertEqual(strip_dates(original), strip_dates(control))
        a = checks.certify_case(control, self.api.kernel)
        self.assertEqual(a[0], run.read(self.out / "H_expected.json")["targets"])

    def test_mutated_packaging(self):
        req = design.request("B")
        folder = Path(self.temp.name) / "pack"
        stage = self.api.process(req, folder)
        run.inspect_tree(ROOT, stage, req, folder)
        path = folder / "input/holdings.csv"
        path.write_bytes(path.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError, "work inventory"):
            run.inspect_tree(ROOT, stage, req, folder)
        altered = deepcopy(req)
        altered["matrix_sha256"]["once"] = "0"*64
        failure = self.api.process(altered, folder.parent / "altered")
        self.assertEqual(failure["status"], "STOP")
        self.assertNotIn("argv", failure)

    def test_no_solver_or_budget(self):
        summary = run.read(self.out / "summary.json")
        self.assertEqual((summary["searches"], summary["trades"], summary["annual_slots"]),
                         (0, 0, "NOT_GRANTED"))
        self.assertFalse(any(k.startswith("_r59_astra_") and k.endswith(".search") for k in sys.modules))
        self.assertFalse(any((self.out / n).exists() for n in
                             ("candidate.json", "targets.csv", "source.json", "status.json", "proof.json")))
        for file in ("sha256.txt", "inputs.sha256"):
            root = self.out if file == "sha256.txt" else ROOT
            for line in (self.out / file).read_text().splitlines():
                h, p = line.split("  ", 1)
                self.assertEqual(run.digest((root / p).read_bytes()), h)


if __name__ == "__main__":
    unittest.main(verbosity=2)
