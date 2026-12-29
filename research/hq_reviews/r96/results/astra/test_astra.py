"""Проверки на закрепленных таблицах и граничных случаях"""

import csv
from decimal import Decimal as D
from fractions import Fraction as Q
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

import analysis as a
import evidence
import run


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class Calculations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        issues = []
        sources = run.load(ROOT, issues)
        if issues:
            raise AssertionError(issues)
        cls.dates, cls.comparison = sources[89]
        cls.pairs, cls.totals = sources[90]
        cls.archive, cls.years = sources[95]
        cls.tables = run.calculate(sources)
        cls.f = {r["group"]: r for r in cls.tables["forecast"]}

    def test_date_weights_not_pair_weights(self):
        f = self.f["ALL"]
        self.assertEqual((f["dates"], f["known"], f["missing"], f["possible"]),
                         (33, 3752, 208, 3960))
        self.assertEqual((f["missing_dates"], f["missing_issues"]), (12, 14))
        equal = sum((D(r["b_score"]) for r in self.dates), D(0))/33
        pooled = sum((D(r["b_score"])*int(r["known"]) for r in self.dates), D(0))/3752
        self.assertLess(abs(Q(equal)-f["b_score"]), Q("1e-20"))
        self.assertGreater(abs(pooled-equal), D("0.000001"))

    def test_credit_reconstruction(self):
        for r in self.dates:
            for model in ("b", "h"):
                pts = a.points(r, model)
                self.assertIn(pts.denominator, (1, 2))
                self.assertLessEqual(abs(pts/int(r["known"])-Q(r[model+"_credit"])), Q("5e-13"))
        self.assertEqual(a.points(dict(known="120", h_credit="0.420833333333"), "h"), Q("50.5"))
        with self.assertRaises(ValueError):
            a.points(dict(known="120", h_credit="0.4201"), "h")

    def test_ranking_and_score_disagree(self):
        for g, expected in (("ALL", (17, 5)), ("FULL_16", (9, 3))):
            self.assertEqual((self.f[g]["better_rank"], self.f[g]["worse_score"]), expected)
        self.assertGreater(self.f["ALL"]["gap_pp"], 0)
        self.assertLess(self.f["FULL_16"]["gap_pp"], 0)
        self.assertGreater(self.f["FULL_16"]["brier_gap"], 0)

    def test_linked_limits(self):
        for r in self.comparison:
            f = self.f[r["year"]]
            self.assertGreater(f["lo"], 0)
            for k, ref in [("lo", "delta_lo"), ("hi", "delta_hi")]:
                self.assertLessEqual(abs(Q(r[ref])-f[k]), Q("1e-12"))
        self.assertGreater(self.f["ALL"]["h_half_lo"], 0)
        self.assertGreater(self.f["ALL"]["b_half_lo"], 0)
        self.assertLess(self.f["OMITTED"]["lo"], 0)
        self.assertGreater(self.f["OMITTED"]["hi"], 0)
        self.assertEqual(self.f["FULL_16"]["lo"], self.f["FULL_16"]["hi"])

    def test_brier_formula_and_ties(self):
        for y in (Q(0), Q(1, 2), Q(1)):
            def loss(p):
                return y*(1-p)**2 + (1-y)*p**2
            b, h = Q(1, 3), Q(19, 40)
            self.assertEqual(loss(b)-loss(h), (b-h)*(b+h-2*y))
            self.assertEqual(loss(Q(1, 2)), Q(1, 4))
            if y == Q(1, 2):
                self.assertNotEqual(loss(b), (b-y)**2)

    def test_coverage_is_not_identical(self):
        alignment = self.tables["alignment"]
        self.assertEqual(sum(r["full_16"] for r in alignment), 21)
        self.assertEqual(sum(r["complete_three"] for r in alignment), 22)
        x, = [r for r in alignment if r["full_16"] != r["complete_three"]]
        self.assertEqual((x["signal"], x["start"], x["end"], x["known"]),
                         ("2019-02-28", "2019-03-01", "2019-04-01", 105))
        for r in alignment:
            original = [p for p in self.pairs if p["year"] == r["year"] and p["signal"] == r["signal"]]
            self.assertEqual(len(original), 3)
            self.assertEqual(r["complete_three"], all(p["residual_bp"] != "" for p in original))

    def test_keys_and_chronology(self):
        self.assertEqual(a.align(self.dates[::-1], self.pairs[::-1])[0], self.tables["alignment"])
        bad = dict(self.dates[0], signal="2018-12-30")
        for dates in ([bad]+self.dates[1:], self.dates+[self.dates[0]], self.dates[1:]):
            with self.assertRaises(ValueError):
                a.align(dates, self.pairs)
        with self.assertRaises(ValueError):
            a.align(self.dates, [dict(p, end=p["start"]) for p in self.pairs])
        with self.assertRaises(ValueError):
            a.money_panel([dict(self.pairs[0], complete_three="0")]+self.pairs[1:], self.totals)

    def test_example_different_scales(self):
        e, = self.tables["example"]
        self.assertEqual((e["b_points"], e["h_points"], e["known"]), (66, 64, 120))
        self.assertGreater(e["brier_gap"], 0)
        self.assertEqual(e["simple_bp"], Q("-29.159633686"))
        self.assertEqual(e["log_bp"], Q("-29.371239402"))
        self.assertNotEqual(e["log_bp"], e["simple_bp"])

    def test_weights_and_sign_reversal(self):
        for s in self.tables["selection"]:
            self.assertEqual(s["omitted"]+s["selected"], s["n"])
            self.assertEqual(s["mean_bp"], s["omitted_contrib_bp"]+s["selected_contrib_bp"])
            self.assertEqual(s["selection_shift_bp"],
                             (s["selected_mean_bp"]-s["omitted_mean_bp"])*s["omitted"]/s["n"])
            if s["year"] == "ALL":
                self.assertEqual((s["n"], s["selected"], s["omitted"]), (33, 22, 11))
                self.assertLess(s["mean_bp"], 0)
                self.assertGreater(s["selected_mean_bp"], 0)
                self.assertLess(s["omitted_contrib_bp"], -s["selected_contrib_bp"])
                for key in ("gap_pp", "brier_gap", "lo", "hi"):
                    self.assertEqual(2*self.f["THREE"][key]+self.f["OMITTED"][key],
                                     3*self.f["ALL"][key])

    def test_calendar_boundaries(self):
        self.assertEqual(len(self.tables["calendar"]), 6)
        for c in self.tables["calendar"]:
            self.assertEqual(c["year_bp"], c["edges_bp"] + c["internal_mean_bp"]*11)
            self.assertEqual(c["year_bp"], 12*c["monthly_bp"])
            self.assertEqual(c["year_bp"] > 0, c["year"] == "2020")
            self.assertEqual((c["s01"], c["effect"]), ("UNKNOWN", "UNCERTAIN"))
            if c["year"] == "2021" and c["pair"] == "B-H":
                self.assertEqual(format(c["edges_bp"], ".2f"), "-77.40")
        bad = [dict(p, start="2021-02-02") if p["signal"] == "2021-01-29" else p for p in self.pairs]
        with self.assertRaises(ValueError):
            a.calendar_panel(self.archive, self.years, bad)


class Output(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory()
        cls.addClassCleanup(sandbox.cleanup)
        cls.out = Path(sandbox.name) / "result"
        cls.report = run.run(ROOT, cls.out)

    def test_status(self):
        summary = json.loads((self.out/"summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary, self.report)
        self.assertEqual((summary["role"], summary["status"], summary["s01"]),
                         ("astra", "OK", "UNKNOWN"))
        self.assertEqual(summary["annual_risk"], "UNKNOWN")

    def test_claims_can_be_located(self):
        records = rows(self.out/"claims.csv")
        self.assertEqual(list(records[0]), "id scope period metric value unit source_path source_key limit".split())
        self.assertEqual(len({r["id"] for r in records}), len(records))
        self.assertEqual(len({(r["period"], r["metric"]) for r in records}), len(records))
        paths = (ROOT / run.MANIFEST).read_text(encoding="utf-8").splitlines()
        allowed = {line.split()[1] for line in paths}
        for c in records:
            self.assertTrue(c["id"].startswith("astra_") and all(c.values()))
            self.assertIn(c["scope"], ("FORECAST", "ARCHIVE"))
            self.assertRegex(c["value"], r"^-?\d+(\.\d+)?$")
            name = c["source_path"]
            if name.startswith(evidence.ROOT):
                path = self.out / Path(name).name
            else:
                self.assertIn(name, allowed)
                path = ROOT/name
            if path.suffix == ".md":
                text = path.read_text(encoding="utf-8")
                self.assertIn(c["source_key"].split(",")[0], text)
                self.assertIn(c["value"].replace(".", ","), text)
                continue
            keys = dict(k.split("=", 1) for k in c["source_key"].split(","))
            field = keys.pop("field")
            row, = [r for r in rows(path) if all(r[k] == v for k, v in keys.items())]
            self.assertEqual(Q(c["value"]), Q(row[field]))

    def test_figure_and_documents(self):
        chart = ET.parse(self.out/"selection.svg")
        labels = [el.text for el in chart.iter() if el.tag.endswith("text")]
        for label in ("+1,07", "-0,31", "+3,82", "+0,002683", "-2,52", "+6,57", "-14,01"):
            self.assertIn(label, labels)
        for filename in ("manuscript.md", "defense.md"):
            body = (self.out/filename).read_text(encoding="utf-8")
            self.assertNotRegex(body, r"\bR\d{2}\b|[\u0451\u0401\u2014\u00b7]")
            self.assertIn("29.01.2021", body)
            for dest in re.findall(r"\]\(([^)]+)\)", body):
                self.assertTrue((self.out/dest).is_file())

    def test_missing_source_retains_forecast(self):
        checked = run.checked
        def without_money(root, path, digest):
            if path.endswith("/pairs.csv"):
                raise FileNotFoundError
            return checked(root, path, digest)
        with patch.object(run, "checked", without_money):
            out = self.out.parent / "partial"
            status = run.run(ROOT, out)
        self.assertEqual(status["status"], "PARTIAL")
        self.assertIn("UNKNOWN", status["issues"][0])
        self.assertTrue((out/"forecast.csv").exists())
        self.assertFalse((out/"selection.csv").exists())

    def test_reject_modified_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root/run.MANIFEST
            file.parent.mkdir(parents=True)
            file.write_text("invalid", encoding="utf-8")
            report = run.run(root, root/"stop")
            self.assertEqual(report["status"], "STOP")
            self.assertEqual(rows(root/"stop/claims.csv")[0]["value"], "UNKNOWN")
