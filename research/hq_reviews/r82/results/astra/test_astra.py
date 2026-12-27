"""Авторские проверки Astra. Срезы и вымышленные испытания разделены"""

from collections import Counter
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import combinations
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as ad
import bindings
import report
import run
import teaching


class Forecast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bindings.verify(ad.ROOT)
        cls.kernel = ad.program().kernel
        with patch.object(ad, "process", side_effect=AssertionError), \
                patch.object(cls.kernel.task, "layout", side_effect=AssertionError):
            cls.out = run.static(ad.ROOT)

    def test_calendar_and_pins(self):
        windows = ad.schedule()
        self.assertEqual(Counter(y for y, _ in windows), {"2019": 12, "2021": 12})
        self.assertEqual([s for (_, s), r in windows.items() if r["replaced"] == "1"], ["2021-08-31"])
        matrices = self.out["matrices"]
        self.assertEqual(len(matrices), 96)
        self.assertEqual({(r["year"], r["signal"], r["model"], r["mode"]) for r in matrices},
                         {(*k, m, mode) for k in windows for m in "HB" for mode in run.MODES})
        for r in matrices:
            self.assertTrue(r["isolated"] and r["matched"])
            self.assertEqual(r["expected"], r["sha256"])
            self.assertLess(r["last_train_exit"], r["signal"])
        with self.assertRaises(ad.Invalid):
            ad.checked(ad.ROOT, ad.CALENDAR, "0"*64)

    def test_slice_is_independent(self):
        year, signal = "2021", "2021-08-31"
        one = ad.forecast_at(year, signal, "B")
        self.assertEqual(list(one["forecast"]["forecasts"]), ["boosted_market"])
        only = {signal: {"boosted_market": one}}
        copy = ad.forecast_at(year, signal, "B", only)
        self.assertEqual(copy, one)
        copy["forecast"]["ids"].reverse()
        self.assertNotEqual(copy, one)
        with self.assertRaises(ad.Invalid):
            ad.forecast_at(year, signal, "B", {signal: {"boosted_market": copy}})
        for key in [("2019", signal, "B"), (year, signal, "H"), (year, signal, "M"),
                    (year, "2021-09-01", "B")]:
            with self.assertRaises(ad.Invalid):
                ad.forecast_at(*key, only)

    def test_every_pair_direct_basket_difference(self):
        # Второй расчет в десятичных числах. Явно меняем 5% + 5% на 4% + 6%
        rows = self.out["pairs"]
        self.assertEqual(len(rows), 23040)
        self.assertEqual(tuple(rows[0]), run.PAIR_FIELDS)
        index = {(r["year"], r["signal"], r["method"], r["mode"], r["source"], r["destination"]):
                 (r["peak_bp"], r["row"]) for r in rows}
        self.assertEqual(len(index), len(rows))
        with localcontext() as ctx:
            ctx.prec = 130
            for y, s in ad.schedule():
                for model, method in ad.METHODS.items():
                    entry = ad.forecast_at(y, s, model)
                    doc = entry["forecast"]
                    matrices = self.kernel.task.forecast((model, s), doc, entry["matrix_sha256"])
                    for mode in run.MODES:
                        matrix = [[Decimal.from_float(x) for x in line] for line in matrices[mode]["rows"]]
                        for i, j in combinations(range(16), 2):
                            changes = [abs(4*r[i]+6*r[j]-5*(r[i]+r[j]))*100 for r in matrix]
                            best = max(changes)
                            expect = Q(best), changes.index(best)+1
                            x, z = doc["ids"][i], doc["ids"][j]
                            self.assertEqual(index[y, s, method, mode, x, z], expect)
                            self.assertEqual(index[y, s, method, mode, z, x], expect)

    def test_ties_by_column_before_row(self):
        ids = list(reversed(range(16)))
        mat = [[0.0]*16 for _ in range(60)]
        for row, i, j in [(0, 0, 2), (3, 0, 1), (12, 0, 1)]:
            mat[row][i], mat[row][j] = -0.125, 0.125
        top = run.peak(run.pair_grid({}, ids, mat))
        self.assertEqual((top["source"], top["destination"], top["row"], top["peak_bp"],
                          top["ties"], top["tied_rows"]), (15, 14, 4, 25, 4, 2))
        with self.assertRaises(ad.Invalid):
            run.pair_grid({}, ids, mat[1:])

    def test_same_row_and_distinct_extrema(self):
        mat = [[0.125]*16 if k % 2 else [-0.125]*16 for k in range(60)]
        winner = run.peak(run.pair_grid({}, list(range(16)), mat))
        self.assertEqual((winner["peak_bp"], winner["gap_bp"], winner["row"], winner["ties"]),
                         (0, 25, 1, 240))
        gap = run.summarize(self.out)["ranking_example"]
        self.assertEqual((gap["low_row"], gap["high_row"], gap["row"]), (21, 11, 2))
        self.assertEqual(format(gap["gap_bp"], ".4f"), "20.4962")

    def test_group_denominators_and_figure(self):
        self.assertEqual(len(self.out["groups"]), 8)
        peaks = {("2019", "history"): "26.9445", ("2019", "boosted_market"): "27.3974",
                 ("2021", "history"): "31.5433", ("2021", "boosted_market"): "28.1019"}
        for r in self.out["groups"]:
            self.assertEqual(format(r["peak_bp"], ".4f"), peaks[r["year"], r["method"]])
            self.assertEqual((r["changed_pair"], r["changed_row"], r["signals"]), (0, 0, 12))
        self.assertEqual(len(self.out["changes"]), 48)
        svg = ElementTree.fromstring(report.figure(self.out["leaders"]))
        self.assertEqual(len(svg.findall(".//{*}circle")), 25)
        self.assertEqual(len(svg.findall(".//{*}path")), 25)


class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = ad.program()
        with patch("subprocess.Popen", side_effect=AssertionError), patch("os.system", side_effect=AssertionError):
            cls.examples, cls.stages, cls.failures = teaching.demonstrate(ad.ROOT)
        cls.first = cls.examples[0]["request"]
        cls.second = cls.examples[1]["request"]

    def reject(self, req, status="STOP"):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"stage"
            error = ad.process(req, path)
            self.assertEqual(error["status"], status, error)
            self.assertEqual(set(error), {"status", "issues"})
            self.assertTrue(error["issues"][0]["reason"] and error["issues"][0]["key"])
            self.assertFalse(list(Path(temp).iterdir()))

    def test_isolated_stages_and_argv(self):
        self.assertEqual(len(self.stages), 48)
        self.assertEqual(len({r["plan_sha256"] for r in self.stages}), 48)
        self.assertFalse(any(n.endswith(".search") and n.startswith("_r66_astra_") for n in sys.modules))
        for item, stage in zip(self.examples, self.stages, strict=True):
            req, res = item["request"], item["response"]
            self.assertTrue(req["synthetic"] is True and stage["isolated"])
            self.assertEqual(list(req["forecast"]["forecasts"]), [ad.METHODS[item["model"]]])
            self.assertEqual(res["cwd"], ".")
            self.assertEqual(res["argv"], ["-I", "-B", "-S", "solve.py", stage["plan_sha256"]])
            self.assertNotIn("targets", req)
            self.assertTrue(all(not Path(k).is_absolute() for k in res["files"]))

    def test_synthetic_balances_and_start_again(self):
        for start in range(0, 48, 12):
            group = self.stages[start:start+12]
            self.assertEqual(len({(r["year"], r["model"]) for r in group}), 1)
            self.assertEqual(group[0]["holding_rows"], 16)
            self.assertEqual(Q(group[0]["settled_usd"]), 100000)
            for i, stage in enumerate(group):
                value, cash, rights = [Q(stage[k]) for k in ("nav_usd", "settled_usd", "rights_usd")]
                self.assertEqual(value-cash-rights, 1360 if i else 0)
                self.assertEqual(rights, 4 if i else 0)
                if i:
                    self.assertEqual(stage["holding_rows"], 17)
                    self.assertEqual(value-Q(group[i-1]["nav_usd"]), Q(3592 if i == 1 else 4029, 1000))
            self.assertEqual(group[-1]["nav_usd"], "100043.882000")

    def test_all_refusals(self):
        self.assertEqual(Counter(r["status"] for r in self.failures), {"STOP": 336, "UNKNOWN": 48})
        self.assertEqual(Counter(r["test"] for r in self.failures),
                         {k: 48 for k in ("other_code", "duplicate_rank", "rank_permutation_rehashed",
                                          "not_synthetic", "other_year", "missing_forecast", "amount",
                                          "missing_evidence")})
        for row in self.failures:
            if row["phase"] == "verify":
                self.assertEqual(row["issues"][0]["reason"], "NO_EXECUTION")
            self.assertEqual(row["status"] == "UNKNOWN", row["test"] == "missing_forecast")

    def test_document_binding_above_numeric_hash(self):
        kernel = self.old.kernel
        for label, bad, _ in teaching.bad_requests(self.first, kernel):
            if label not in ("other_code", "rank_permutation_rehashed"):
                continue
            doc, hashes = bad["forecast"], bad["matrix_sha256"]
            cases = kernel.task.forecast((bad["model"], bad["signal"]), doc, hashes)
            self.assertEqual(set(cases), set(run.MODES))
            self.assertEqual(hashes == self.first["matrix_sha256"], label == "other_code")
            self.reject(bad)

    def test_bad_signal_book_and_types(self):
        for fields in [dict(synthetic=1), dict(op="solve"), dict(year="2020"), dict(model="M"),
                       dict(model="B"), dict(date=self.first["signal"]), dict(synthetic=None),
                       dict(matrix_sha256={k: "0"*64 for k in run.MODES})]:
            self.reject(dict(self.second, **fields))
        self.reject({k: v for k, v in self.first.items() if k != "state"}, "UNKNOWN")

    def test_balanced_but_invalid_opening(self):
        req = deepcopy(self.first)
        req["holdings"][0]["held_shares"] = "1"
        req["state"]["settled_usd"] = "99990.000000"
        self.reject(req)

    def test_security_and_calendar_order(self):
        for key in ("holdings", "quotes"):
            self.reject(dict(self.second, **{key: list(reversed(self.second[key]))}))
        wrong = deepcopy(self.second)
        for quote in wrong["quotes"]:
            quote["next_session"] = self.examples[2]["request"]["quotes"][0]["next_session"]
        self.reject(wrong)

    def test_stage_reuse_or_link(self):
        with TemporaryDirectory() as temp:
            parent = Path(temp)
            work = parent/"stage"
            req = self.first
            self.assertEqual(ad.process(req, work), self.examples[0]["response"])
            before = (work/"plan.json").read_bytes()
            self.assertEqual(ad.process(self.second, work)["status"], "STOP")
            self.assertEqual((work/"plan.json").read_bytes(), before)
            other = parent/"link"
            other.symlink_to(work, target_is_directory=True)
            self.assertEqual(ad.process(dict(req, op="verify"), other)["status"], "STOP")
        self.assertEqual(ad.process(self.first)["status"], "STOP")

    def test_reject_modified_plan(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)/"stage"
            res = ad.process(self.second, work)
            self.assertEqual(res["status"], "OK")
            plan = work/"plan.json"
            plan.write_bytes(plan.read_bytes()+b"\n")
            with self.assertRaises(self.old.kernel.common.Reject):
                self.old.kernel.task.read_task(work, res["files"]["plan.json"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
