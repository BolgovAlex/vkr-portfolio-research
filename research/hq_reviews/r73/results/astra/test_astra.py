"""Авторские проверки на фиксированных вымышленных условиях, без решателя"""

import csv
from fractions import Fraction as Q
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import adapter
import binding
import examples as ex
import run


class Target(unittest.TestCase):
    def test_isolated_json_and_no_io(self):
        q = ex.request(3)
        before, cwd = json.dumps(q), Path.cwd()
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            with binding.isolated("_test_target_r73", HERE/"adapter.py") as a:
                result = a.process(q)
        self.assertEqual(cwd, Path.cwd())
        self.assertEqual(before, json.dumps(q))
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(result, dict(status="OK", x="10000/119997", shares=83, boundary="INNER"))
        self.assertEqual(adapter.process(ex.request(10)), dict(status="OK", x="0", shares=0, boundary="ZERO"))

    def test_unknown_and_malformed(self):
        q = ex.request(3)
        invalid = [None, [], {}, dict(q, op="packet"), dict(q, bp=5), dict(q, down_bp=-10_000),
                   dict(q, up_bp=q["down_bp"]), dict(q, up_bp=-800), dict(q, price_cents=0),
                   dict(q, capital_micro=0), dict(q, bp=None, price_cents=-1)]
        for field in ("bp", "up_bp", "down_bp", "capital_micro", "price_cents"):
            for value in (True, False, [], "3", 3.0):
                invalid.append({**q, field: value})
            for item in ({**q, field: None}, {k: v for k, v in q.items() if k != field}):
                answer = adapter.process(item)
                self.assertEqual(answer["status"], "UNKNOWN")
                self.assertTrue(answer["reason"])
        for bad in invalid:
            r = adapter.process(bad)
            self.assertEqual(r["status"], "STOP")
            self.assertTrue(r["reason"])

    def test_boundary_signs(self):
        for bp in (3, 10):
            for up, down, boundary in ((100, 50, "CAP"), (-20, -50, "ZERO"),
                                       (bp, -2, "ZERO"), (100, bp, "CAP"),
                                       (bp+2, bp-2, "ZERO"), (10_000, -9999, "ZERO")):
                r = adapter.process(ex.request(bp, up, down))
                self.assertEqual(r["boundary"], boundary)
                if boundary == "CAP":
                    x = Q(r["x"])
                    self.assertEqual(10*x + bp*x/10_000, 1)
        for row in ex.equalities():
            self.assertEqual(row["slope"], 0)
            self.assertEqual(row["boundary"], "ZERO" if row["case"] == "LEFT" else "CAP")

    def test_one_micro_at_first_lot(self):
        threshold = 1_199_970_000
        for delta, count in ((-1, 0), (0, 1), (1, 1)):
            q = dict(ex.request(3), capital_micro=threshold+delta)
            self.assertEqual(adapter.process(q)["shares"], count)
        q = dict(ex.request(3), capital_micro=threshold*10**10-1)
        self.assertEqual(adapter.process(q)["shares"], 10**10-1)

    def test_exact_target_by_product_coefficients(self):
        # Производная произведения двух множителей имеет знак производной логарифма
        for row in ex.targets():
            x, bp = row["x"], row["bp"]
            u, d = row["up_bp"]-bp, row["down_bp"]-bp
            delta = (u+d)*10_000 + 2*u*d*x
            if row["boundary"] == "ZERO":
                self.assertLessEqual(delta, 0)
            elif row["boundary"] == "CAP":
                self.assertGreaterEqual(delta, 0)
            else:
                self.assertEqual(delta, 0)
                self.assertLess(u*d, 0)
            self.assertEqual(row["fee_lot_usd"]*10_000, row["price_usd"]*row["shares"]*bp)

    def test_floor_mechanisms(self):
        rows = ex.targets()
        drops = {r["case"]: r for r in ex.changes(rows)}
        self.assertTrue(all(r["residual"] == 0 for r in drops.values()))
        self.assertEqual(drops["CAP_LOT"]["shares_drop"], 1)
        self.assertEqual(drops["SAME_LOT"]["shares_drop"], 0)
        self.assertGreater(drops["SAME_LOT"]["continuous_drop"], 0)
        self.assertEqual(drops["FLOOR_ZERO"]["shares_drop"], 5)
        tenth = next(r for r in rows if r["case"] == "FLOOR_ZERO" and r["bp"] == 10)
        self.assertGreater(tenth["x"], 0)
        self.assertEqual(tenth["shares"], 0)


class Kink(unittest.TestCase):
    def setUp(self):
        self.rows = {(r["case"], r["bp"]): r for r in ex.holds()}

    def test_strict_transition(self):
        for case, action, lots, margin in (("BUY", "BUY", 70, Q(100000, 20001)), ("SELL", "SELL", 29, Q(5))):
            a, b = self.rows[case, 3], self.rows[case, 10]
            self.assertEqual((a["continuous_action"], a["target_shares"]), (action, lots))
            self.assertEqual((b["continuous_action"], b["target_shares"]), ("HOLD_STRICT", 50))
            self.assertEqual(a["trigger_bp"], b["trigger_bp"])
            self.assertEqual(b["hold_margin_bp"], margin)
            self.assertGreater(b["left"], 0)
            self.assertLess(b["right"], 0)

    def test_active_constraint_touch_and_floor(self):
        touch = self.rows["TOUCH", 10]
        self.assertEqual((touch["left"], touch["hold_margin_bp"], touch["change_shares"]), (0, 0, 0))
        cap = self.rows["ACTIVE_CAP", 10]
        self.assertEqual(cap["upper"], cap["h"])
        self.assertGreater(cap["right"], 0)
        self.assertEqual(cap["continuous_action"], "HOLD_CAP")
        floor = self.rows["ROUND_HOLD", 3]
        self.assertGreater(floor["x"], floor["h"])
        self.assertEqual(floor["change_shares"], 0)
        self.assertEqual(floor["hold_margin_bp"], Q(-5, 25001))

    def test_each_side_by_expanded_product(self):
        for r in self.rows.values():
            h, x, f = r["h"], r["x"], Q(r["bp"], 10000)
            a, b = Q(r["up_bp"], 10000), Q(r["down_bp"], 10000)
            total = (1+h*a)*(1+h*b)
            for s, label in ((-1, "left"), (1, "right")):
                u, d, k = a-s*f, b-s*f, 1+s*f*h
                self.assertEqual(2*total*r[label], (u+d)*k+2*u*d*h)
                if 0 < x < r["upper"] and s*(x-h) > 0:
                    self.assertEqual((u+d)*k+2*u*d*x, 0)

    def test_sell_to_zero_and_buy_to_cap(self):
        sell = ex.holding("SYNTHETIC-ZERO", -10, -20, Q(1, 20), 3)
        buy = ex.holding("SYNTHETIC-CAP", 100, 50, Q(1, 20), 10)
        self.assertEqual(sell["x"], 0)
        self.assertEqual(buy["x"], buy["upper"])
        self.assertEqual(10*buy["x"]+buy["fee_continuous_share"], 1)


class Copies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.points, cls.bad, cls.files = binding.check_versions(run.inputs(ROOT))

    def test_independent_pins_and_modules(self):
        self.assertEqual(self.files[3], (ROOT/run.PREFIX/"sources.sha256").read_text())
        def pins(bp):
            return {k: v for v, k in (s.split() for s in self.files[bp].splitlines())}
        a, b = pins(3), pins(10)
        self.assertEqual(len(a), 28)
        self.assertEqual(a.keys(), b.keys())
        changed = [k for k in a if a[k] != b[k]]
        self.assertEqual(len(changed), 8)
        self.assertEqual({Path(k).name for k in changed if k.startswith("r66/")},
                         {"geometry.py", "common.py", "program.sha256"})
        self.assertFalse(any(n.startswith("_astra_r73_") for n in sys.modules))

    def test_turnover_capital_and_tangent(self):
        for r in self.points:
            bp = r["bp"]
            self.assertEqual(r["turnover"], Q(1, 20))
            self.assertEqual(r["after_usd"], 100_000-Q(bp, 2))
            self.assertEqual(r["d_capital"], Q(-bp, 5000))
            self.assertEqual(r["shifted_after"], 1-Q(52*bp, 10**7))
            self.assertEqual((r["free"], r["affine_rows"]), (2, 15))
            self.assertGreater(min(r["total_slack"], r["issue_slack"]), 0)
            self.assertEqual((r["point_residual"], r["tangent_residual"]), (0, 0))

    def test_geometry_only_rejected(self):
        self.assertEqual(len(self.bad), 2)
        for r in self.bad:
            self.assertEqual(r["status"], "STOP")
            self.assertTrue(r["rejected_file"].endswith("kelly/geometry.py"))
            self.assertEqual(abs(r["budget_residual_usd"]), Q(7, 2))
            self.assertEqual(abs(r["tangent_residual"]), Q(7, 5000))

    def test_program_files_must_match(self):
        with binding.isolated("_test_r73_assembly", ROOT/run.PREFIX/"assemble.py") as a:
            with tempfile.TemporaryDirectory() as tmp:
                version = a.build(Path(tmp)/"bad_test", 3)
                with self.assertRaises(ValueError):
                    a.verify(version, 10)
                with self.assertRaises(ValueError):
                    a.build(Path(tmp)/"invalid", True)

    def test_bundle_and_interfaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"out"
            run.main(ROOT, out)
            for line in (out/"sha256.txt").read_text().splitlines():
                sha, name = line.split("  ")
                self.assertEqual(hashlib.sha256((out/name).read_bytes()).hexdigest(), sha)
            for bp in (3, 10):
                self.assertEqual(self.files[bp], (out/f"files_{bp}.sha256").read_text())
            for item in [json.loads((out/"example.json").read_text()), *json.loads((out/"exceptions.json").read_text())]:
                self.assertEqual(adapter.process(item["request"]), item["response"])
            with (out/"holding.csv").open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), 10)
            ElementTree.parse(out/"figure.svg")
            section = (out/"section.md").read_text()
            self.assertIn("83,33542", section)
            self.assertIn("29,999820", section)
            with self.assertRaises(FileExistsError):
                run.main(ROOT, out)


if __name__ == "__main__":
    unittest.main()
