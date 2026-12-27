"""Авторские проверки на точных входах без вычисления нового портфеля"""

from fractions import Fraction as Q
import hashlib
import importlib.util
import itertools
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adapter
from adapter import geo as k
import run


def replace(items, i, value):
    return (*items[:i], value, *items[i+1:])


class Geometry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = dict(adapter.cases())

    def test_pivot_and_augmented_rank(self):
        independent = [("a", (0, 2, 1), 2), ("b", (1, 0, 1), 3)]
        rows = [*independent, ("d", (1, 4, 3), 7)]
        for order in itertools.permutations(rows):
            space = k.reduce_rows(order, 3)
            self.assertEqual((space.rank, space.augmented, space.free), (2, 2, (2,)))
            self.assertEqual(space.origin, (3, 1, 0))
            self.assertEqual(space.columns, ((-1, Q(-1, 2), 1),))
        bad = k.reduce_rows([*rows, ("conflict", (1, 4, 3), 6)], 3)
        self.assertEqual((bad.rank, bad.augmented, bad.dimension), (2, 3, None))
        with self.assertRaisesRegex(k.Refusal, "INCONSISTENT"):
            bad.lift(())

    def test_affine_space_and_tangents(self):
        for name, item in self.cases.items():
            rows = k.equations(item["c"], item["e"], item["face"])
            s = k.reduce_rows(rows, 17)
            if name == "incompatible":
                self.assertEqual(s.conflict, "cap/1")
                continue
            self.assertEqual(len(s.columns) + s.rank, 17)
            self.assertEqual(len(rows), len(s.dependent) + s.rank)
            self.assertEqual(s.lift(s.coordinates(item["point"])), item["point"])
            for _, row, rhs in rows:
                self.assertEqual(k.dot(row, s.origin), rhs)
                self.assertTrue(all(k.dot(row, v) == 0 for v in s.columns))
            for j, v in enumerate(s.columns):
                coords = s.coordinates(v, vector=True)
                self.assertEqual(coords, tuple(int(i == j) for i in range(len(s.free))))
                self.assertEqual(s.lift(coords, vector=True), v)

    def test_box_bounds_attained(self):
        item = self.cases["inactive_total"]
        basis = k.basis(item["c"], item["e"], item["face"])
        center = basis.coordinates(item["point"])
        radii = Q(1, 1000), Q(1, 2000)
        box = basis.box(center, radii)
        vertices = [basis.lift([c+s*r for c, s, r in zip(center, signs, radii)])
                    for signs in itertools.product((-1, 1), repeat=2)]
        self.assertEqual(box, tuple((min(row), max(row)) for row in zip(*vertices)))
        self.assertNotEqual(box[0][0], box[0][1])

    def test_lift_rejects_not_tangent(self):
        item = self.cases["mixed_active"]
        s = k.basis(item["c"], item["e"], item["face"])
        with self.assertRaisesRegex(k.Refusal, "NOT_TANGENT"):
            s.coordinates((1,) + (0,)*16, vector=True)
        with self.assertRaisesRegex(k.Refusal, "OFF_AFFINE_SPACE"):
            s.coordinates((0,)*17)

    def test_mixed_transfer(self):
        item = self.cases["mixed_active"]
        space = k.basis(item["c"], item["e"], item["face"])
        data = run.transfer(item, k.certify(**item), space)
        bad, good = data["frozen"], data["joint"]
        self.assertEqual(bad["budget_error"]*100000, Q(3, 5))
        self.assertEqual(bad["cap_excess"]*100000, Q(3, 50))
        self.assertEqual(bad["total_excess"]*100000, Q(12, 25))
        self.assertEqual(good["capital_delta"], -Q(3, 500090))
        self.assertEqual(good["derivative"], 0)
        self.assertGreater(bad["derivative"], 0)
        with self.assertRaisesRegex(k.Refusal, "ABS_BUDGET"):
            k.primal(bad["point"], item["c"], item["e"], item["face"])

    def test_one_side_special_case(self):
        for name in ("buy_only", "sell_only"):
            item = self.cases[name]
            space = k.basis(item["c"], item["e"], item["face"])
            self.assertEqual(len(space.free), 9)
            self.assertTrue(all(v[0] == sum(v) == 0 for v in space.columns))

    def test_full_and_projected_hessian(self):
        for name in ("mixed_active", "sell_only", "inactive_total"):
            i = self.cases[name]
            s = k.basis(i["c"], i["e"], i["face"])
            y = s.coordinates(i["point"])
            terms = k.pullback(s, y, i["returns"])
            d = tuple(Q(j+1) for j in range(len(y)))
            w = s.lift(d, vector=True)
            slope = [w[0] + k.dot(r, w[1:]) for r in i["returns"]]
            self.assertEqual(slope, [k.dot(b, d) for b in terms["slopes"]])
            direct = -sum((v/g)**2 for v, g in zip(slope, terms["gross"]))/60
            self.assertLess(direct, 0)
            self.assertEqual(k.dot(d, [k.dot(row, d) for row in terms["hessian"]]), direct)
            self.assertFalse(any(terms["gradient"]))

    def test_activity_and_budget_are_independent(self):
        item = self.cases["inactive_total"]
        face = item["face"]
        for altered, key in [(face._replace(total=True), "TOTAL"),
                             (face._replace(sign=replace(face.sign, 0, -1)), "SIDE/1"),
                             (face._replace(low=replace(face.low, 0, True)), "BOUND/1")]:
            result = k.certify(**(item | dict(face=altered)))
            self.assertEqual((result["status"], result["reason"]), ("STOP", key))

    def test_shape_and_exactness(self):
        item = self.cases["buy_only"]
        for patch, key in [(dict(e=0.0), "EXACT_RATIONAL_REQUIRED"),
                           (dict(returns=item["returns"][:-1]), "SCENARIO_SHAPE"),
                           (dict(returns=((-2,)*16,)*60), "RETURN")]:
            self.assertEqual(k.certify(**(item | patch))["reason"], key)

    def test_dual_elimination(self):
        self.assertEqual(k.two_bounds([(-1, 0, 0), (1, 0, 1), (2, -1, 0), (-2, 1, 0)]),
                         (Q(1, 2), 1))
        with self.assertRaisesRegex(k.Refusal, "DUAL_EMPTY"):
            k.two_bounds([(-1, 0, 0), (0, 1, 0), (0, -1, -1)])

    def test_cap_hold_and_redundant_total(self):
        for name in ("hold_at_cap", "multiple_held_caps", "eight_caps", "all_hold"):
            i = self.cases[name]
            r = k.certify(**i)
            self.assertEqual((r["status"], r["dimension"]), ("OK", 0))
            if i["face"].total:
                self.assertIn("total", r["dependent"])
            for j in range(16):
                if i["face"].cap[j] and not i["face"].sign[j]:
                    self.assertGreater(r["dual"].beta[j], 0)
                    self.assertLess(abs(r["dual"].z[j]), 1)

    def test_weak_kink_is_not_a_lot_proof(self):
        r = k.certify(**self.cases["weak_hold"])
        self.assertEqual((r["status"], r["dual"].z[0], r["lots"]), ("OK", 1, "UNKNOWN"))

    def test_original_dual_rejects_mutations(self):
        i = self.cases["hold_at_cap"]
        d = k.certify(**i)["dual"]
        for change, key in [(dict(h=d.h + 1), "FEE_DUAL"), (dict(lam=Q(-1)), "LAMBDA"),
                            (dict(z=replace(d.z, 0, Q(2))), "SUBGRADIENT/1"),
                            (dict(z=replace(d.z, 0, Q(0))), "STATIONARITY/1"),
                            (dict(alpha=replace(d.alpha, 0, Q(1))), "COMPLEMENT/1")]:
            with self.assertRaisesRegex(k.Refusal, key):
                k.audit(**i, dual=d._replace(**change))

    def test_nonunique_dual_unique_primal(self):
        i = self.cases["eight_caps"]
        d = k.certify(**i)["dual"]
        eps = Q(1, 10**6)
        alternate = d._replace(lam=d.lam + eps,
                               beta=tuple(v-eps if j < 8 else v for j, v in enumerate(d.beta)),
                               alpha=tuple(v+eps if j >= 8 else v for j, v in enumerate(d.alpha)))
        self.assertTrue(k.audit(**i, dual=alternate)["unique"])

    def test_rank_defect_and_flat_witness(self):
        i = self.cases["flat_direction"]
        r = k.certify(**i)
        self.assertEqual((r["status"], r["scenario_rank"], r["projected_rank"]), ("UNKNOWN", 16, 8))
        self.assertTrue(r["kkt"])
        self.assertEqual(run.counterexample("flat_direction", i)["conclusion"], "SAME_GROSS")

    def test_zero_dimensional_face_can_fail(self):
        for name in ("negative_cap_dual", "profitable_escape"):
            i = self.cases[name]
            r = k.certify(**i)
            self.assertEqual((r["dimension"], r["reason"], r["status"]), (0, "DUAL_EMPTY", "UNKNOWN"))
            self.assertGreater(run.counterexample(name, i)["min_delta_gross"], 0)

    def test_nonstationary_pair(self):
        i = self.cases["mixed_active"]
        flat_returns = ((Q(0),)*16,)*60
        self.assertEqual(k.certify(**(i | dict(returns=flat_returns)))["reason"], "TANGENT_GRADIENT")

    def test_standalone_contract(self):
        spec = importlib.util.spec_from_file_location("standalone_astra", HERE / "adapter.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        rows = module.examples()
        self.assertEqual(len(rows), len({r["case"] for r in rows}))
        self.assertTrue(all(set(r) == {"case", "status", "rank", "dimension"} for r in rows))
        self.assertEqual([sum(r["status"] == s for r in rows) for s in ("OK", "UNKNOWN", "STOP")], [10, 3, 1])
        for r in rows:
            if r["status"] == "OK":
                self.assertEqual(r["dimension"] + r["rank"], 17)

    def test_input_guards(self):
        self.assertEqual(hashlib.sha256((HERE / "inputs.sha256").read_bytes()).hexdigest(), run.INPUTS)
        run.verify(HERE.parents[4])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(k.Refusal, "MISSING"):
                run.verify(Path(tmp))
            path = Path(tmp) / (HERE / "inputs.sha256").read_text().splitlines()[0].split("  ")[1]
            path.parent.mkdir(parents=True)
            path.write_bytes(b"")
            with self.assertRaisesRegex(k.Refusal, "DIGEST"):
                run.verify(Path(tmp))


if __name__ == "__main__":
    unittest.main()
