"""Проверки переноса, лимитов и артефактов R49"""

from copy import deepcopy
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r49.results.sol_1.inputs import CASES, MODELS, SCOPE, load
from research.hq_reviews.r49.results.sol_1.risk import limits, robust_radius, witness
from research.hq_reviews.r49.results.sol_1.run import inventory
from research.hq_reviews.r49.results.sol_1.study import assemble, publish


def reversed_keys(value):
    if isinstance(value, dict):
        return {key: reversed_keys(item) for key, item in reversed(value.items())}
    if isinstance(value, list):
        return [reversed_keys(item) for item in value]
    return value


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.book = dict(positions={
            "C": dict(held=0, change=2, exit=False),
            "B": dict(held=3, change=-3, exit=True),
            "A": dict(held=4, change=-4, exit=True),
            "Z": dict(held=0, change=0, exit=False),
        }, outside_zero={"FE": 0})
        self.before = {"A": 4, "B": 3, "C": 0, "Z": 0}
        self.day = dict(scope=SCOPE, t=0, marks={"A": 123, "C": 450})
        self.fills = {"A": 0, "B": -3, "C": 1}

    def test_move_then_resume_from_json(self):
        originals = deepcopy((self.book, self.before, self.day, self.fills))
        first = inventory(self.book, self.before, self.day, self.fills)
        self.assertEqual(first, dict(scope=SCOPE, after={"A": 4, "B": 0, "C": 1, "Z": 0},
                                     value={"A": 4_920_000, "B": 0, "C": 4_500_000, "Z": 0},
                                     equity=9_420_000, failed_exit=["A"]))
        self.assertEqual(originals, (self.book, self.before, self.day, self.fills))
        carry = json.loads(json.dumps(first))["after"]
        second = inventory(self.book, carry, dict(scope=SCOPE, t=1, marks={"A": 100, "C": 600}), {})
        self.assertEqual(second["after"], first["after"])
        self.assertEqual(second["equity"], 10_000_000)
        self.assertEqual(second["failed_exit"], ["A"])
        self.assertIsNot(second["after"], carry)
        self.assertEqual(carry, first["after"])
        with self.assertRaisesRegex(ValueError, "D0 отличается по B|D0 отличается по C"):
            inventory(self.book, carry, self.day, self.fills)

    def test_explicit_rejection_and_marks(self):
        with self.assertRaisesRegex(ValueError, "fills.*A"):
            inventory(self.book, self.before, self.day, {"B": -3, "C": 1})
        with self.assertRaisesRegex(ValueError, "UNKNOWN.*A"):
            inventory(self.book, self.before, dict(self.day, marks={"C": 450}), self.fills)
        with self.assertRaisesRegex(ValueError, "before.*FE"):
            inventory(self.book, dict(self.before, FE=0), self.day, self.fills)
        with self.assertRaisesRegex(ValueError, "SYNTHETIC_ONLY"):
            inventory(self.book, self.before, dict(self.day, scope="STRICT"), self.fills)

    def test_wrong_side_overfill_and_execution_after_D0(self):
        for bad in (1, -5, True):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "по A"):
                inventory(self.book, self.before, self.day, dict(self.fills, A=bad))
        with self.assertRaisesRegex(ValueError, "только D0.*A"):
            inventory(self.book, self.before, dict(self.day, t=1), self.fills)


class RadiusTests(unittest.TestCase):
    def test_center_point_full_and_unknown_are_distinct(self):
        for values, fixed, status, radius in (
            ({"A": 20}, 100, "CENTER_VIOLATION", None),
            ({"A": 10}, 90, "POINT_ONLY", Fraction(0)),
            ({"A": 1, "B": 2}, 50, "FULL_RANGE", Fraction(1)),
            ({"A": 0}, 0, "UNKNOWN", None),
        ):
            with self.subTest(status=status):
                result = robust_radius(values, fixed)
                self.assertEqual((result.status, result.radius), (status, radius))

    def test_two_caps_can_bind_at_different_corners(self):
        values = {str(i): 31 for i in range(10)}
        result = robust_radius(values, 90)
        self.assertEqual((result.radius, result.binding), (Fraction(5, 31), ("80", "10")))
        first, second = witness(values, 90, result)
        self.assertEqual(first["down"], [])
        self.assertEqual(second["up"], ["0"])
        self.assertEqual(len(second["down"]), 9)
        for corner in (first, second):
            self.assertEqual(corner["slack_at_boundary"], "0")
            self.assertLess(Fraction(corner["violating_slack"]), 0)

    def test_exact_bound_against_independent_corner_enumeration(self):
        for values, fixed, governing in (
            ({"A": 2, "B": 17, "C": 14}, 150, "10"),
            ({str(i): 10 for i in range(11)}, 30, "80"),
        ):
            with self.subTest(governing=governing):
                result = robust_radius(values, fixed)
                self.assertEqual(result.status, "BOUNDED")
                self.assertEqual(result.binding, (governing,))
                radius = result.radius
                assert radius is not None
                for x, min_allowed in ((radius, True), ((radius + 1) / 2, False)):
                    worst = []
                    for signs in product((-1, 1), repeat=len(values)):
                        moved = [v * (1 + x * sign) for v, sign in zip(values.values(), signs, strict=True)]
                        equity = sum(moved)
                        nav = fixed + equity
                        worst.append(min(4 * nav - 5 * equity, nav - 10 * max(moved)))
                    self.assertEqual(min(worst) >= 0, min_allowed)
                    if min_allowed:
                        self.assertEqual(min(worst), 0)


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed, cls.tape, cls.examples, cls.targets = load(ROOT)
        cls.result = assemble(inventory, cls.seed, cls.tape, cls.examples, cls.targets)

    def test_full_path_and_cash_invariance(self):
        selected = {(row["case"], row["model"], row["t"]): row for row in self.result["limits.csv"]}
        self.assertEqual(len(selected), 75)
        self.assertEqual(len(self.result["positions.csv"]), 1_475)
        positions = {}
        for row in self.result["positions.csv"]:
            key = row["case"], row["model"], row["security_id"]
            positions.setdefault(key, []).append(row)
        for (case, model, sid), path in positions.items():
            saved = self.examples[case][model]
            start = self.seed["books"][model]["positions"][sid]
            self.assertEqual((path[0]["before"], path[0]["requested"]), (start["held"], start["change"]))
            self.assertEqual(path[0]["target_before_cut"], self.targets[model][sid])
            self.assertEqual(path[0]["filled"], saved["fills"].get(sid, 0))
            for t, row in enumerate(path):
                self.assertEqual((row["t"], row["after"]), (t, saved["after"][sid]))
                if t:
                    self.assertEqual((row["before"], row["requested"], row["filled"]), (row["after"], 0, 0))
                cents = self.tape[case][t]["marks"].get(sid)
                self.assertEqual(row["value"], row["after"] * cents * 10_000 if row["after"] else 0)

        for case, model in product(CASES, MODELS):
            saved = self.examples[case][model]
            book = self.seed["books"][model]
            baseline_rights = sum(right["amount"] for right in book["rights"])
            for clearing in self.seed["settlement_days"].values():
                rights, cash, pending = baseline_rights, book["cash"] - saved["debit"], saved["proceeds"]
                for t in range(5):
                    if t == clearing[-1] + 1:
                        cash, pending = cash + pending, 0
                    rights += saved["grant"][t] - saved["pay"][t]
                    cash += saved["pay"][t]
                    row = selected[case, model, t]
                    values = {sid: positions[case, model, sid][t]["value"] for sid in book["positions"]}
                    independently = limits(values, cash + pending + rights)
                    self.assertEqual(row["nav"], independently.nav)
                    self.assertEqual(row["nav"], row["equity"] + row["fixed"])

    def test_examples_and_scope(self):
        receipt = json.loads((HERE / "output" / "receipt.json").read_bytes())
        self.assertEqual(receipt["strict"], dict(status="STOP", reason="FE_NONSESSION", reads=0))
        self.assertEqual(receipt["real_coverage"], "UNKNOWN")
        self.assertEqual(receipt["decision_keys"], 59)
        for row in self.result["duration.csv"]:
            case, model, condition = (row[key] for key in ("case", "model", "condition"))
            expected = {"80": case == "BUY_ONLY",
                        "10": model == "B" and case != "MARK",
                        "FAILED_EXIT": case in {"NONE", "BUY_ONLY"}}[condition]
            self.assertEqual((row["count"], row["longest"]), (5, 5) if expected else (0, 0))
        radii = {(row["case"], row["model"], row["t"]): row for row in self.result["radius.csv"]}
        self.assertEqual(radii["MARK", "H", 0]["radius"], Fraction(9_293_651_571, 137_366_050_000))
        self.assertEqual(radii["MARK", "B", 4]["radius"], Fraction(213_358_529, 37_850_645_000))
        self.assertIsNone(radii["BUY_ONLY", "B", 4]["radius"])
        first = self.result["common_radius.csv"][0]
        self.assertEqual((first["determining_models"], first["radius"]), ("B", "86380343/12609410000"))
        for case, model, t in radii:
            row = radii[case, model, t]
            expected = row["status"] == "CENTER_VIOLATION"
            sample = self.result["radius_witnesses.json"][case][model][str(t)]
            self.assertEqual((sample["scope"], sample["t"]), (SCOPE, t))
            for corner in sample["corners"]:
                self.assertLess(Fraction(corner["violating_slack"]), 0)
                if expected:
                    self.assertEqual(corner["violating_radius"], "0")
                else:
                    self.assertEqual(Fraction(corner["slack_at_boundary"]), 0)

    def test_published_bytes_and_input_order(self):
        reordered = reversed_keys([self.seed, self.tape, self.examples, self.targets])
        with TemporaryDirectory() as dest:
            destpath = Path(dest)
            publish(destpath, assemble(inventory, *reordered))
            output = HERE / "output"
            self.assertEqual({p.name for p in destpath.iterdir()}, {p.name for p in output.iterdir()})
            for path in destpath.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
