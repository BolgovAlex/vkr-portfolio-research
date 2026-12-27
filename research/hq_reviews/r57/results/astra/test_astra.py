"""Авторские проверки без восстановления отсутствующего счета"""

import csv
import json
import re
import sys
import unittest
from decimal import Decimal as Dec, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from observed import FEES, MODELS, MODES, PAIRS, PERIODS, SCOPE, read_inputs

ROOT = HERE.parents[4]
OUT = HERE / "output"
TOL = Dec("2e-17")
DELTA = Dec("1.005").ln() * 10000 / 12


def number(r):
    f = Q(r)
    return Dec(f.numerator) / Dec(f.denominator)


def group(rows, fee, mode, period=None):
    return [r for r in rows if int(r["fee_bp"]) == fee and r["mode"] == mode
            and (period is None or r["period"] == period)]


def difference(x):
    return 0 if abs(x) < TOL else (1 if x > 0 else -1)


def region_sign(l, r, slope, intercept):
    # Знак на всем интервале по двум концам. Значения для z не подставляются
    left = difference(slope * l + intercept)
    right = difference(slope * r + intercept)
    if l == r:
        return left
    if left * right < 0 or left == right == 0:
        raise AssertionError("unpartitioned interval")
    return left or right


def label(l, r, slope, intercept):
    signs = (region_sign(l, r, slope, intercept + DELTA),
             region_sign(l, r, slope, intercept),
             region_sign(l, r, slope, intercept - DELTA))
    return {(-1, -1, -1): "BELOW_NEG", (0, -1, -1): "AT_NEG", (1, -1, -1): "NEGATIVE",
            (1, 0, -1): "ZERO", (1, 1, -1): "POSITIVE", (1, 1, 0): "AT_POS",
            (1, 1, 1): "ABOVE_POS"}[signs]


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = read_inputs(ROOT)
        cls.tables = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8") as stream:
                cls.tables[file.stem] = list(csv.DictReader(stream))
        cls.growth = {}
        with localcontext() as ctx:
            ctx.prec = 55
            for day in raw["daily"]:
                if day["date"] not in ("2020-01-31", "2020-02-28"):
                    continue
                b, k = int(day["fee_bp"]), day["model"]
                for mode in MODES:
                    end = Dec(day["nav_micro"])
                    if day["date"] == "2020-02-28" and mode == "EXIT":
                        end -= Dec(day["equity_micro"]) * b / 10000
                    cls.growth[b, mode, k, day["date"]] = (end / 100000000000).ln()*10000

    def absolute(self, b, mode, k, period):
        jan = self.growth[b, mode, k, "2020-01-31"]
        total = self.growth[b, mode, k, "2020-02-28"]
        return {"jan": jan, "feb": total-jan, "mean": total/2}[period]

    def gap(self, b, mode, pair, period):
        return self.absolute(b, mode, pair[0], period) - self.absolute(b, mode, pair[2], period)

    def test_hashes_scopes_and_unknown(self):
        names = set()
        for line in (OUT / "sha256.txt").read_text().splitlines():
            digest, name = line.split()
            self.assertEqual(sha256((OUT / name).read_bytes()).hexdigest(), digest)
            names.add(name)
        self.assertEqual(names, {p.name for p in OUT.iterdir()} - {"sha256.txt"})
        for rows in self.tables.values():
            self.assertEqual({r["scope"] for r in rows}, {SCOPE})
            self.assertEqual({r["status"] for r in rows}, {"FIXED"})
        self.assertEqual({r["model"] for r in self.tables["levels"]}, set(MODELS))
        self.assertEqual(len(self.tables["levels"]), 12)
        for k in ("conditions", "regions", "months", "boundaries"):
            self.assertEqual({r["missing"] for r in self.tables[k]}, {"UNKNOWN"})
        summary = json.loads((OUT / "summary.json").read_text())
        self.assertEqual((summary["z"], summary["submission"]), ("UNKNOWN", "STOP"))

    def test_invalid_input_rejected(self):
        read = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda p: b"" if p.name == "daily.csv" else read(p)):
            with self.assertRaisesRegex(ValueError, "STOP: .*daily.csv"):
                read_inputs(ROOT)

    def test_path_cash_and_logs(self):
        for b in FEES:
            for mode in MODES:
                rows = group(self.tables["effects"], b, mode)
                self.assertEqual(tuple(r["pair"] for r in rows), PAIRS)
                for col in ("jan_gap_micro", "end_gap_micro"):
                    self.assertEqual(int(rows[0][col]) + int(rows[1][col]), int(rows[2][col]))
                for col in ("jan_ratio", "feb_ratio", "total_ratio"):
                    self.assertEqual(Q(rows[0][col]) * Q(rows[1][col]), Q(rows[2][col]))
                for r in rows:
                    self.assertEqual(Q(r["jan_ratio"]) * Q(r["feb_ratio"]), Q(r["total_ratio"]))
                    for period in PERIODS:
                        self.assertLess(abs(Dec(r[period+"_bp"]) - self.gap(b, mode, r["pair"], period)), TOL)
        ref = group(self.tables["effects"], 10, "MARK")
        self.assertEqual([int(r["end_gap_micro"]) for r in ref], [2283275570, -61960860, 2221314710])

    def test_tariff_and_closing_interaction(self):
        self.assertEqual(len(self.tables["sensitivity"]), 9)
        for r in self.tables["sensitivity"]:
            a, e, f, u = (self.gap(b, mode, r["pair"], r["period"]) for b in FEES for mode in MODES)
            expected = dict(base=a, both=u, difference=u-a, fee_first=f-a, fee_second=u-e,
                            exit_first=e-a, exit_second=u-f, interaction=u-f-e+a,
                            fee_average=(f-a+u-e)/2, exit_average=(e-a+u-f)/2)
            for k, value in expected.items():
                self.assertLess(abs(Dec(r[k + "_bp"]) - value), TOL)
            if r["period"] == "jan":
                self.assertEqual(Dec(r["interaction_bp"]), 0)
            if r["pair"] == "B-M" and r["period"] == "mean":
                self.assertGreater(Dec(r["fee_first_bp"]), 0)
                self.assertLess(Dec(r["fee_second_bp"]), 0)

    def test_every_boundary_and_region(self):
        self.assertEqual(len(self.tables["conditions"]), 12)
        for row in self.tables["conditions"]:
            b, mode, period = int(row["fee_bp"]), row["mode"], row["period"]
            p, a, d = (self.gap(b, mode, pair, period) for pair in PAIRS)
            borders = group(self.tables["boundaries"], b, mode, period)
            self.assertEqual(len(borders), 17)
            cuts = [Dec("-Infinity")]
            for edge in borders:
                v = (number(edge["coef_p"]) * p + number(edge["coef_a"]) * a
                     + number(edge["coef_delta"]) * DELTA)
                self.assertLess(abs(v - Dec(edge["cut_bp"])), TOL)
                self.assertEqual(row[edge["event"] + "_bp"], edge["cut_bp"])
                self.assertEqual(len(cuts), int(edge["cut_id"]))
                self.assertGreater(v, cuts[-1])
                cuts.append(v)
            cuts.append(Dec("Infinity"))
            cells = group(self.tables["regions"], b, mode, period)
            self.assertEqual(len(cells), 35)
            for i, cell in enumerate(cells):
                l, r = cuts[(i+1)//2], cuts[i//2+1]
                self.assertEqual(cell["kind"], "POINT" if l == r else "OPEN")
                for key, v in (("left_bp", l), ("right_bp", r)):
                    if v.is_infinite():
                        self.assertEqual(Dec(cell[key]), v)
                    else:
                        self.assertLess(abs(Dec(cell[key])-v), TOL)
                half = Dec("0.5")
                coeffs = dict(forecast=(half, p/2), allocation=(-half, (a+d)/2),
                              interaction=(-1, p), forecast_first=(1, 0), allocation_second=(-1, d))
                for key, (slope, intercept) in coeffs.items():
                    self.assertEqual(cell[key], label(l, r, slope, intercept))
                for key, slope in (("average", d), ("forecast_first", 2*d)):
                    intercept = (p/2)**2 - ((a+d)/2)**2 if key == "average" else -d*d
                    v = region_sign(l, r, slope, intercept)
                    self.assertEqual(cell["larger_"+key], {0: "EQUAL", 1: "FORECAST", -1: "ALLOCATION"}[v])

    def test_two_month_conditions(self):
        self.assertEqual(len(self.tables["months"]), 4)
        for row in self.tables["months"]:
            b, mode = int(row["fee_bp"]), row["mode"]
            p, f, m = (self.gap(b, mode, "B-H", h) for h in PERIODS)
            for key, c in (("zero", 0), ("plus", DELTA)):
                x, y = Dec(row[f"jan_{key}_bp"]), Dec(row[f"feb_{key}_bp"])
                z = Dec(row[f"sum_{key}_bp"])
                self.assertLess(abs((x+p)/2-c), TOL)
                self.assertLess(abs((y+f)/2-c), TOL)
                self.assertLess(abs((z/2+m)/2-c), TOL)
                self.assertLess(abs(x+y-z), TOL)

    def test_chapter_contract(self):
        src = (OUT / "section.md").read_text()
        self.assertTrue(src.startswith("## "))
        self.assertTrue(300 <= len(src.split()) <= 550)
        self.assertEqual(len(re.findall(r"^\|---", src, re.M)), 1)
        self.assertEqual(re.findall(r"\]\(([^)]+)\)", src), ["figure.svg"])
        self.assertRegex(src, r"!\[.{60,}\]\(figure.svg\)")
        self.assertNotRegex(src, r"R[0-9]+|S01|MARK|EXIT|FIXED|UNKNOWN|[\u0401\u0451\u2014\u00b7]")
        self.assertIn("2 221,31 USD", src)
        self.assertIn("статистичес", src.split("\n\n")[-1])
        defense = (OUT / "defense.md").read_text()
        self.assertEqual(defense.count("?"), 2)
        self.assertLess(len(defense.split()), 320)
        svg = ElementTree.parse(OUT / "figure.svg").getroot()
        self.assertTrue(1100 <= int(svg.attrib["width"]) <= 1300)
        self.assertTrue(all(int(n.attrib["font-size"]) >= 16 for n in svg.findall(".//{*}text")))
        for key in ("#2269A3", "#007666", "#A34817", "31.12.2019", "28.02.2020", "2 221,31 USD"):
            self.assertIn(key, (OUT / "figure.svg").read_text())


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
