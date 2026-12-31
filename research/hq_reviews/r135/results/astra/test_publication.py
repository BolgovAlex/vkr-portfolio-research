"""Проверки публикации на агрегатах, без чтения рыночного потока"""

import csv
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r135.results.astra import release

OUT = Path(__file__).with_name("output")


class Protection(unittest.TestCase):
    def test_complements(self):
        tables = dict(models=[dict(name=m,period="STRICT",moved=21,tiny=n,transfer_bp=.0123)
                              for m,n in (("x",20),("y",2),("z",3))],
                      decisions=[dict(period=p,left=l,right=r,growth_bp=.0123,simple_bp=.0567,
                                      lost_value_bp=.0456)
                                 for p in ("STRICT","ALL","LATE")
                                 for l,r in (("x","keep"),("y","x"),("y","z"))],
                      intervals=[dict(period="ALL",left="y",right="x",metric="growth",
                                      status="OK",estimate=.0123,lower=-1.,upper=1.)])
        public = release.public(tables)
        self.assertEqual(tables["models"][0]["transfer_bp"], .0123)
        self.assertIsNone(public["models"][0]["transfer_bp"])
        self.assertEqual(public["intervals"][0]["status"], "WITHHELD")
        for r in public["decisions"]:
            if "x" in (r["left"], r["right"]):
                self.assertIsNone(r["growth_bp"])
            elif r["period"] == "STRICT":
                self.assertEqual(r["simple_bp"], .057)
            else:
                self.assertIsNone(r["simple_bp"])
                self.assertIsNone(r["lost_value_bp"])
                self.assertEqual(r["growth_bp"], .012)


def records(file):
    with (OUT / (file+".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@unittest.skipUnless((OUT/"summary.json").is_file(), "До выпуска агрегатов")
class Publication(unittest.TestCase):
    def test_counts(self):
        summary = json.loads((OUT/"summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "COMPLETE")
        fits = summary["budget"]["fits_per_depth"]
        self.assertLessEqual(fits, 235)
        for t in records("training"):
            if t["period"] == "ALL":
                self.assertEqual(int(t["fits"]), fits)
            if t["period"] == "STRICT":
                self.assertEqual(int(t["fits"]), summary["scope"]["strict_rank_ok"])
            self.assertEqual(int(t["stages"]), int(t["fits"])*32)
            self.assertLessEqual(int(t["mixed_trees"]), int(t["depth_two"]))
            self.assertLessEqual(int(t["depth_two"]), int(t["root_splits"]))
            self.assertLessEqual(int(t["root_splits"]), int(t["stages"]))
            if t["model"] == "stumps":
                self.assertEqual(int(t["depth_two"]), 0)
        for m in records("models"):
            self.assertLessEqual(int(m["tiny"]), int(m["moved"]))
            self.assertLessEqual(int(m["moved"]), int(m["forecasts"]))
            if m["transfer_release"] == "WITHHELD":
                self.assertEqual(m["transfer_bp"], "")

    def test_paired(self):
        paired = records("paired")
        self.assertEqual(len(paired), len({(r["period"],r["left"],r["right"]) for r in paired}))
        for r in paired:
            self.assertEqual(r["rho_n"], r["quarter_n"])
            for p, suffix in (("rho",""),("quarter","_bp")):
                n = int(r[p+"_n"])
                self.assertEqual(n, sum(int(r[p+j]) for j in ("_wins","_ties","_losses")))
                if n:
                    self.assertAlmostEqual(float(r[p+"_win_share"]), int(r[p+"_wins"])/n)
                    self.assertAlmostEqual(float(r[p+"_left"+suffix])-float(r[p+"_right"+suffix]),
                                           float(r[p+"_diff"+suffix]))

    def test_support(self):
        actions = {(r["period"],r["left"],r["right"]):r for r in records("decisions")}
        for r in actions.values():
            self.assertLessEqual(int(r["growth_n"]), int(r["simple_n"]))
            self.assertLessEqual(int(r["lost_value_n"]), int(r["lost_mass_n"]))
            if r["release"] == "WITHHELD":
                self.assertTrue(all(not v for k,v in r.items() if k.endswith("_bp")))
        for c in records("intervals"):
            if c["status"] == "WITHHELD":
                self.assertFalse(c["estimate"] or c["lower"] or c["upper"])
            if c["metric"] in ("growth","lost_mass","lost_value"):
                row = actions[c["period"],c["left"],c["right"]]
                self.assertEqual(c["n"], row[c["metric"]+"_n"])
                self.assertEqual(c["estimate"], row[c["metric"]+"_bp"])
