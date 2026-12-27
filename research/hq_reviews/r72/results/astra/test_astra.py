"""Авторские проверки relative, доказанных границ и публикации"""

import importlib.util
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run
from adapter import process


class Interface(unittest.TestCase):
    def test_isolated_load_and_exchange(self):
        spec = importlib.util.spec_from_file_location("single_r72_astra", HERE / "adapter.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        q = dict(op="relative", x0=30, x1=90, y0=40, y1=60)
        saved, cwd = deepcopy(q), Path.cwd()
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            spec.loader.exec_module(module)
            answer = module.process(q)
        self.assertEqual(Path.cwd(), cwd)
        self.assertEqual(saved, q)
        self.assertEqual(json.loads(json.dumps(answer)), dict(status="OK", ratio="2", sign=1))

    def test_sign_survives_rounding_and_operand_swap(self):
        n = 10**19
        a = process(run.request((n, n+1, n+1, n+2)))
        b = process(run.request((n+1, n+2, n, n+1)))
        self.assertEqual((a["sign"], b["sign"]), (1, -1))
        self.assertEqual(Q(a["ratio"])*Q(b["ratio"]), 1)
        self.assertEqual(run.bp(Q(a["ratio"])), "0.00000000")
        self.assertEqual(process(run.request((1, 2, 3, 6))), dict(status="OK", ratio="1", sign=0))

    def test_invalid_missing_and_conflict(self):
        q = run.request((1, 1, 1, 1))
        bad = [[], None, {}, dict(q, op="price")]
        for field in run.FIELDS:
            bad.append({k: v for k, v in q.items() if k != field})
            for value in (True, False, [], "1", 1.0, -1, 0):
                bad.append({**q, field: value})
            answer = process({**q, field: None})
            self.assertEqual(answer["status"], "UNKNOWN")
            self.assertTrue(answer["reason"])
        bad.append(dict(q, y1=None, x1=0))
        for item in bad:
            result = process(item)
            self.assertEqual(result["status"], "STOP")
            self.assertTrue(result["reason"])


class Quantization(unittest.TestCase):
    def test_half_even_flip_and_nonpositive(self):
        example, _ = run.examples()
        self.assertEqual(example["original"]["response"]["ratio"], "5151/5150")
        self.assertEqual(example["response"]["ratio"], "5151/5200")
        self.assertEqual(example["request"]["y1"], 52)
        self.assertEqual(example["outcome"], "INVERSION")
        with self.assertRaises(ValueError):
            run.box((1, 2, 3, 4), Q(1, 2), Q(1))

    def test_ties_and_identity(self):
        self.assertEqual(run.compare((4, 6, 8, 12), (4, 6, 8, 12), Q(1), Q(1))["outcome"], "TIE")
        self.assertEqual(run.compare((4, 3, 4, 4), (4, 2, 4, 2), Q(1), Q(1, 2))["outcome"], "TIE_CREATED")
        self.assertEqual(run.compare((4, 3, 8, 6), (4, 2, 8, 3), Q(1), Q(1, 2))["outcome"], "TIE_BROKEN")
        for group in ((7, 8, 9, 10), (9, 9, 9, 9)):
            result = run.compare(group, group, Q(1), Q(1))
            self.assertEqual((result["bound_lo"], result["bound_hi"]), (1, 1))

    def test_integer_products_and_envelope(self):
        # Независимый пересчет множителей по каждой дате и проверка строгого фильтра
        for c in product((2, 3, 4, 5), repeat=4):
            for a, b in product((Q(1, 2), Q(2, 3), Q(5, 4)), repeat=2):
                smooth = [p*s for p, s in zip(c, (a, b, a, b))]
                quantized = tuple(round(v) for v in smooth)
                r = run.compare(c, quantized, a, b)
                self.assertEqual(smooth[1]/smooth[0]/(smooth[3]/smooth[2]), r["source_ratio"])
                self.assertLessEqual(r["bound_lo"], r["residual"])
                self.assertLessEqual(r["residual"], r["bound_hi"])
                if r["outcome"] == "INVERSION":
                    self.assertTrue(r["inversion_candidate"])

    def test_outward_decimals(self):
        for x in (Q(1), Q(2, 3), Q(3, 2), Q(10**45+1, 10**45)):
            with localcontext() as ctx:
                ctx.prec = 100
                exact = (Decimal(x.numerator)/Decimal(x.denominator)).ln()*10000
            self.assertLessEqual(Decimal(run.bp(x, -1)), exact)
            self.assertGreaterEqual(Decimal(run.bp(x, 1)), exact)
            self.assertLessEqual(abs(Decimal(run.bp(x))-exact), Decimal("0.000000005"))

    def test_synthetic_baskets(self):
        full, cash, right = run.synthetic()
        self.assertEqual(full["ratio"], full["scaled_ratio"])
        self.assertEqual([r["inversion"] for r in (full, cash, right)], [0, 1, 1])
        self.assertEqual(cash["scaled_y"], Q(181, 200))
        self.assertEqual(right["scaled_y"], Q(331, 400))


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.windows, cls.active, cls.raw, cls.scale_rows = run.load(run.inputs(ROOT))
        cls.scales = run.scale_map(cls.scale_rows)
        cls.data, cls.counts = run.project(cls.raw, cls.scales, cls.active)
        cls.rows = list(run.cases(cls.windows, cls.active, cls.data, cls.scales))

    def test_key_coverage_and_no_substitution(self):
        self.assertEqual(len(self.rows), 5760)
        self.assertEqual(self.counts["close", "UNKNOWN"], 43)
        self.assertEqual(self.counts["close", "active_unknown"], 3)
        self.assertEqual(self.counts["signal", "UNKNOWN"], 1)
        keys = [{(r["signal"], r["x"], r["y"]) for r in self.rows
                 if r["status"] == "OK" and r["mode"] == m} for m in run.MODES]
        self.assertEqual(len(keys[0]), 1440)
        self.assertTrue(all(k == keys[0] for k in keys))
        usual = [r for r in self.raw if r["phase"] in ("close", "signal")]
        self.assertEqual(run.project(usual, self.scales, self.active)[0], self.data)

    def test_unavailable_endpoint_and_missing_inside(self):
        changed = dict(self.data)
        first = self.windows[0]
        s = first["signal"]
        key = ("close", s, first["end"], self.active[s][0])
        changed[key] = (None,)*4
        stats = run.aggregate(list(run.cases([first], self.active, changed, self.scales)), [first])
        self.assertTrue(all(r["unknown"] == 15 and r["known"] == 105 for r in stats))
        issue = run.ranks([first], changed, self.active)[0]
        self.assertIsNone(issue["m0"])
        self.assertEqual(issue["known"], 15)

    def test_source_conflict_and_repeated_key(self):
        first = self.raw[0]
        for rows in ([first, first], [dict(first, m0_cents="1")], [dict(first, status="UNKNOWN")],
                     [dict(first, source_cents="")], [dict(first, source_cents="0")]):
            with self.assertRaises(ValueError):
                run.project(rows, self.scales, self.active)
        with self.assertRaises(ValueError):
            run.scale_map([self.scale_rows[0]]*2)

    def test_prefixes_no_late_rows(self):
        checks = run.prefixes(self.windows, self.active, self.raw, self.scale_rows, self.data)
        self.assertEqual(len(checks), 24)
        self.assertEqual(sum(r["unknown_pairs"] for r in checks), 16*120)
        self.assertEqual(sum(r["complete_pairs"] for r in checks), 8*120)
        last = self.windows[1]["end"]
        prices = [dict(r, source_cents="invalid") if r["date"] > last else r for r in self.raw]
        scales = [r for r in self.scale_rows if r["date"] <= last]
        self.assertEqual(checks, run.prefixes(self.windows, self.active, prices, scales, self.data))

    def test_all_ratios_by_independent_growth_comparison(self):
        # Независимая ориентация пар по местам и максимумы по разбросу ошибок выпусков
        stats = run.aggregate(self.rows, self.windows)
        rank = {(r["signal"], r["security_id"]): r for r in run.ranks(self.windows, self.data, self.active)}
        for r in self.rows:
            a = rank[r["signal"], r["x"]][r["mode"]]
            b = rank[r["signal"], r["y"]][r["mode"]]
            self.assertEqual(r["sign"], (a < b) - (a > b))
        for w in self.windows:
            s = w["signal"]
            for j, mode in enumerate(run.MODES):
                factors = []
                for security in self.active[s]:
                    u, v = run.endpoints(self.data, w, security)
                    factors.append(Q(v[j], u[j])/Q(v[0], u[0]))
                record = next(r for r in stats if r["signal"] == s and r["mode"] == mode)
                self.assertEqual(run.bp(max(factors)/min(factors)), record["max_abs_bp"])

    def test_annual_summary(self):
        pooled = [r for r in run.aggregate(self.rows, self.windows) if r["signal"] == "ALL"]
        self.assertEqual([r["inversions"] for r in pooled], [0, 0, 3, 0])
        self.assertEqual([r["candidates"] for r in pooled], [0, 8, 8, 8])
        self.assertTrue(all(r["ties"] == r["source_ties"] == r["unknown"] == 0 for r in pooled))
        self.assertEqual([r["max_abs_bp"] for r in pooled],
                         ["0.00000000", "5.13440723", "3.62825219", "3.26128591"])

    def test_publishable_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"repeat"
            run.main(ROOT, out)
            for record in (out/"sha256.txt").read_text().splitlines():
                sha, name = record.split("  ")
                self.assertEqual(sha, run.digest(out/name))
            section = (out/"section.md").read_text()
            self.assertIn("figure.svg", section)
            self.assertIn("5,1344", section)
            ElementTree.parse(out/"figure.svg")
            self.assertEqual(len(run.read(out/"candidates.csv")), 24)
            for r in run.read(out/"relative.csv"):
                self.assertLessEqual(Q(r["lo_bp"]), Q(r["delta_bp"]))
                self.assertLessEqual(Q(r["delta_bp"]), Q(r["hi_bp"]))
            example = json.loads((out/"example.json").read_text())
            for item in [example, *json.loads((out/"exceptions.json").read_text())]:
                self.assertEqual(process(item["request"]), item["response"])
            with self.assertRaises(FileExistsError):
                run.main(ROOT, out)


if __name__ == "__main__":
    unittest.main()
