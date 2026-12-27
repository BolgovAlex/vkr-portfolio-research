"""Авторские проверки без решения портфельной задачи"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import math
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adapter as a
import attribution as at
import report
import run

ROOT = HERE.parents[4]


def request() -> dict:
    return dict(signal="2020-01-31", method="history", interp="separate",
                ids=[f"A{i}" for i in range(16)], matrix=[["0"] * 16 for _ in range(60)])


def sign(x, y):
    return "+" if x > y else "-" if x < y else "0"


class Adapter(unittest.TestCase):
    def test_constant_and_no_mutation(self):
        r = request()
        before = deepcopy(r)
        ans = a.process(r)
        self.assertEqual(ans["status"], "OK")
        self.assertEqual(ans["growth_bp"], ans["mean_bp"])
        self.assertEqual(ans["growth_bp"], "-2.399712046071707192206361")
        self.assertEqual(ans["signs"]["drag"], "0")
        self.assertEqual(r, before)

    def test_strict_jensen_and_identical_totals(self):
        r = request()
        r["matrix"][0][:2] = ["1.0", "-1"]
        self.assertEqual(D(a.process(r)["drag_bp"]), 0)
        r["matrix"][0][1] = "0"
        self.assertGreater(D(a.process(r)["drag_bp"]), 0)

    def test_unknown(self):
        for key in request():
            r = request()
            del r[key]
            self.assertEqual(a.process(r)["status"], "UNKNOWN")
        r = request()
        r["matrix"][1][4] = ""
        ans = a.process(r)
        self.assertEqual((ans["status"], ans["issues"][0]["key"]), ("UNKNOWN", "matrix/2/A4"))

    def test_errors(self):
        for key, value in [("signal", "2020-02-31"), ("method", "b"), ("interp", "auto"),
                           ("matrix", [[]] * 60), ("matrix", [["0"] * 16] * 59),
                           ("ids", ["A"] * 16), ("ids", [" "] * 16)]:
            self.assertEqual(a.process(request() | {key: value})["status"], "STOP")
        for value in ["NaN", "inf", "0_1", "1/2", " 1", 0.1, True, "-20", "-21"]:
            r = request()
            r["matrix"][0][0] = value
            self.assertEqual(a.process(r)["status"], "STOP")

    def test_unknown_boundary(self):
        self.assertEqual(a.log_bp(1 + Q(1, 10**90)).sign(), "UNKNOWN")
        self.assertIsNone(at.leading([a.Band(-2, -1), a.Band(1, 3)]))
        self.assertEqual(a.log_bp(Q(1)).sign(), "0")
        self.assertEqual(run.reversal({"mean": a.ZERO, "growth": a.ZERO}), "UNKNOWN")

    def test_ln_enclosure(self):
        with localcontext() as ctx:
            ctx.prec = 120
            for x in [Q(1, 5), Q(3, 2), Q(1) - Q(1, 10**35), a.A, Q(1, 10**20)]:
                ref = (D(x.numerator) / D(x.denominator)).ln() * 10_000 * a.SCALE
                band = a.log_bp(x)
                self.assertLessEqual(band.lo, ref)
                self.assertGreaterEqual(band.hi, ref)

    def test_equal_limit_and_symmetry(self):
        p = at.split(Q(2), Q(2), [Q(1, 5), Q(-1, 5)])
        self.assertEqual([D(i.show()) for i in p], [50, -50])
        p = at.split(Q(1), Q(11, 10), [Q(3), Q(-1)])
        q = at.split(Q(11, 10), Q(1), [Q(-3), Q(1)])
        self.assertEqual([i.scale(-1) for i in p], q)

    def test_permutation(self):
        plain, swapped = at.example()
        self.assertEqual(D(plain["first_bp"]), 0)
        self.assertLess(abs(D(swapped["first_bp"]) - D(100) / 13), D("1e-24"))
        self.assertEqual(D(swapped["first_bp"]), -D(swapped["second_bp"]))
        self.assertEqual(plain["total_bp"], swapped["total_bp"])

    def test_flip_is_possible(self):
        h, b = request(), request()
        b["method"] = "boosted_market"
        for i, row in enumerate(b["matrix"]):
            row[:] = (["-0.5"] if i < 30 else ["0.6"]) * 16
        effects, _, _ = next(at.paired(a.decode(h), a.decode(b)))
        self.assertEqual(run.reversal(effects), "YES")
        self.assertEqual(effects["mean"].sign(), "+")


class Published(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = run.analyze(ROOT)
        cls.cases = list(run.inputs(ROOT))

    def test_all_levels_by_direct_fee(self):
        by_key = {(r["signal"], r["method"], r["interp"]): r for r in self.tables["levels"]}
        self.assertEqual(len(by_key), 48)
        with localcontext() as ctx:
            ctx.prec = 96
            for signal, ids, ranks, cases in self.cases:
                for k, (req, _) in cases.items():
                    gross = [(1 + sum(map(D, row), D(0)) / 20) / D("1.00024") for row in req["matrix"]]
                    g = sum((x.ln() for x in gross), D(0)) * 10000 / 60
                    m = (sum(gross, D(0)) / 60).ln() * 10000
                    row = by_key[(signal, *k)]
                    for name, value in (("growth", g), ("mean", m), ("drag", m - g)):
                        self.assertLess(abs(D(row[name + "_bp"]) - value), D("1e-24"))
                    self.assertGreater(m, g)

    def test_exact_signs_without_logarithms(self):
        """Сравнение произведений и степеней средних на точных рациональных числах"""
        by_key = {(r["signal"], r["interp"], int(r.get("scenario", 0))): r
                  for r in self.tables["pairs"] + self.tables["omit"]}
        self.assertEqual(len(by_key), 24 * 61)
        for signal, _, _, cases in self.cases:
            for mode in a.MODES:
                x, y = [[1 + sum(map(Q, row)) / 20 for row in cases[k, mode][0]["matrix"]]
                        for k in a.METHODS]
                sx, sy, prod = sum(x), sum(y), math.prod(y) / math.prod(x)
                for i in range(61):
                    row = by_key[signal, mode, i]
                    mu = (sy - y[i-1]) / (sx - x[i-1]) if i else sy / sx
                    ratio = prod * x[i-1] / y[i-1] if i else prod
                    self.assertEqual(row["mean_sign"], sign(mu, 1))
                    self.assertEqual(row["growth_sign"], sign(ratio, 1))
                    self.assertEqual(row["drag_sign"], sign(mu ** (59 if i else 60), ratio))

    def test_all_assets_and_signals(self):
        self.assertEqual(len(self.tables["assets"]), 384)
        with localcontext() as ctx:
            ctx.prec = 60
            for pair in self.tables["pairs"]:
                assets = [r for r in self.tables["assets"]
                          if r["signal"] == pair["signal"] and r["interp"] == pair["interp"]]
                self.assertEqual(len(assets), 16)
                for k in ("mean_bp", "growth_bp", "drag_bp"):
                    self.assertLess(abs(sum(D(v[k]) for v in assets) - D(pair[k])), D("17e-24"))
                self.assertEqual(pair["top"], max(assets, key=lambda x: abs(D(x["growth_bp"])))["security_id"])

    def test_rank_guard(self):
        signal, _, ranks, cases = self.cases[0]
        matrix = cases["history", "once"][1][0]
        i, j = sorted(range(60), key=lambda k: matrix[k][0])[:2]
        for status in ("STOP", "UNKNOWN"):
            bad = matrix.copy()
            bad[i] = matrix[j]
            if status == "STOP":
                bad[j] = matrix[i]
            with self.assertRaises(a.Issue) as err:
                run.confirm(ranks, bad, signal)
            self.assertEqual(err.exception.reply["status"], status)

    def test_missing_and_modified_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(a.Issue) as err:
                run.verify(root)
            self.assertEqual(err.exception.reply["status"], "UNKNOWN")
            target = root / run.RANKS
            target.parent.mkdir(parents=True)
            target.write_bytes(b"")
            with self.assertRaises(a.Issue) as err:
                run.verify(root)
            self.assertEqual(err.exception.reply["status"], "STOP")

    def test_chapter_claims(self):
        stats = report.overview(self.tables)
        self.assertEqual(stats["by_mode"]["once"], stats["by_mode"]["separate"])
        d = stats["by_mode"]["once"]
        self.assertEqual((len(d["positive"]), len(d["negative"]), d["stable"]["growth"]), (4, 8, 12))
        self.assertEqual((stats["drop_reversals"], stats["sign_reversals"], stats["sign_unknown"]), (0, 0, 0))
        self.assertEqual((d["unstable_assets"], d["changed_top"], len(d["variable_top"])), (7, 71, 5))
        self.assertLess(D(stats["max_interpolation_bp"]["growth"]), D("1e-14"))
        nearest = stats["closest_drop"]
        self.assertEqual((nearest["signal"], nearest["scenario"]), ("2020-01-31", "18"))
        self.assertTrue(all(r["asset_signs_same"] == 16 and r["omit_top_same"] == 60
                            for r in self.tables["interpolation"]))
        svg = report.figure([r for r in self.tables["pairs"] if r["interp"] == "separate"])
        self.assertEqual(len(ElementTree.fromstring(svg).findall(".//{*}circle")), 13)


if __name__ == "__main__":
    unittest.main()
