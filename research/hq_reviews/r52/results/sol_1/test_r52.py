"""Проверки точных минимумов и свидетелей R52"""

from dataclasses import replace
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r52.results.sol_1.inputs import HANDOFF, MODELS, InputError, Key, load
from research.hq_reviews.r52.results.sol_1.linear import Claim, Need, adverse_example, concentration_claims, need_for
from research.hq_reviews.r52.results.sol_1.run import write_outputs
from research.hq_reviews.r52.results.sol_1.search import minimum
from research.hq_reviews.r52.results.sol_1.study import calculate


def direct_margin(form, values, symbols, price_key):
    estimate = form.constant + sum(form.coefficients[key] * value for key, value in values.items())
    if price_key:
        return Fraction(estimate, 10) - form.coefficients[price_key] * values[price_key]
    stocks = sum(form.coefficients[key] * value for key, value in values.items() if symbols[key].price)
    return Fraction(4 * estimate, 5) - stocks


class ExactTests(unittest.TestCase):
    def test_strict_violation_and_admissible_touch(self):
        key = Key("P:A", "A", "A", True, 5, 4, 6, 5)
        keys = {key.name: key}
        passing = Claim("H", "80", None, 1, 5, {key.name: -1}, 0)
        failing = Claim("H", "80", None, 1, -6, {key.name: 1}, -1)
        for claim, broken in ((passing, -1), (failing, 0)):
            with self.subTest(claim=claim.saved_status):
                compact = need_for(claim, keys, "BAND20", keys)
                self.assertEqual(minimum((compact,)).fixed, (key.name,))
                self.assertEqual(compact.worst({key.name}), 0)
                for mode in ("BAND20", "OPEN"):
                    margin, changes, unbounded = adverse_example(claim, keys, mode, keys)
                    self.assertEqual((margin, changes[key.name]), (broken, 6))
                    self.assertEqual(unbounded, mode == "OPEN")
        known_low = Claim("H", "10", key.name, 1, 0, {key.name: 1}, 5)
        self.assertEqual(minimum((need_for(known_low, keys, "OPEN", keys),)).fixed, ())

    def test_lexicographic_first_is_not_always_largest_loss(self):
        result = minimum((Need("A", 12, {"a": 4, "b": 7, "c": 8}),))
        self.assertEqual(result.fixed, ("b",))
        self.assertEqual(result.analytic_lower, 1)

    def test_joint_bound_can_exceed_every_individual_bound(self):
        needs = (Need("left", 1, {"a": 1, "b": 1}), Need("right", 1, {"c": 1, "d": 1}))
        result = minimum(needs)
        self.assertEqual(result.fixed, ("a", "c"))
        self.assertEqual(result.analytic_lower, 1)
        self.assertEqual([(a.size, a.found) for a in result.attempts], [(1, False), (2, True)])

    def test_search_against_small_independent_enumeration(self):
        data = {"a": None, "b": 2, "c": 3, "d": 5, "e": 0}
        other: dict[str, int | None] = {"a": 3, "b": 5, "c": 0, "d": 2, "e": 4}
        for budget1, budget2 in ((0, 0), (1, 3), (2, 8), (3, 5), (5, 8), (9, 9), (12, 12)):
            with self.subTest(budget1=budget1, budget2=budget2):
                def allowed(candidate):
                    for weights, budget in ((data, budget1), (other, budget2)):
                        left = [loss for name, loss in weights.items() if name not in candidate]
                        if None in left or sum(loss for loss in left if loss is not None) > budget:
                            return False
                    return True

                brute = next(candidate for r in range(6) for candidate in combinations(sorted(data), r)
                             if allowed(candidate))
                self.assertEqual(minimum((Need("x", budget1, data), Need("y", budget2, other))).fixed, brute)


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys, cls.forms = load(ROOT)
        cls.tables = calculate(cls.keys, cls.forms)
        cls.claims = {claim.label: claim for claims in concentration_claims(cls.keys, cls.forms).values()
                      for claim in claims}

    def test_individual_sizes_and_saved_margin(self):
        rows = self.tables["margins.csv"]
        self.assertEqual(len(rows), 138)
        prices = [name for name, key in self.keys.items() if key.price]
        saved = {name: key.actual for name, key in self.keys.items()}
        for row in rows:
            claim = self.claims[row["claim"]]
            margin = direct_margin(self.forms[row["model"], "FULL"], saved, self.keys, claim.price_key)
            self.assertEqual(row["saved_margin_micro"], margin)
            # В закрепленном наборе все запасы положительны
            self.assertGreater(margin, 0)
            forced = 0
            losses = []
            for name in prices:
                key, coefficient = self.keys[name], claim.coefficients[name]
                if row["mode"] == "OPEN" and coefficient < 0:
                    forced += 1
                elif coefficient:
                    adverse = key.high if coefficient < 0 else key.low if row["mode"] == "BAND20" else 0
                    losses.append((key.actual - adverse) * coefficient)
            left = sum(losses)
            finite = 0
            for loss in sorted(losses, reverse=True):
                if left <= claim.saved:
                    break
                left -= loss
                finite += 1
            self.assertEqual(row["min_prices"], forced + finite)
            self.assertGreaterEqual(row["worst_oriented_margin_micro"], 0)

    def test_joint_minima_and_each_deletion_witness(self):
        sizes = {(x["mode"], x["model"]): x for x in self.tables["packages.csv"]}
        self.assertEqual([sizes["OPEN", model]["min_prices"] for model in (*MODELS, "ALL")], [11, 8, 11, 11])
        self.assertEqual([sizes["BAND20", model]["min_prices"] for model in (*MODELS, "ALL")], [3, 3, 3, 5])
        common = sizes["BAND20", "ALL"]
        self.assertEqual([self.keys[key].symbol for key in common["fixed_keys"].split()],
                         ["FE", "PAYX", "RSG", "SYY", "WMT"])
        self.assertEqual(common["fixed_keys"], common["forced_keys"])
        self.assertEqual(sizes["BAND20", "M"]["analytic_lower"], 3)
        for row in self.tables["deletions.csv"]:
            package = sizes[row["mode"], row["model"]]
            changes = {key: int(value) for item in row["quote_overrides"].split() for key, value in [item.split("=")]}
            self.assertEqual(changes.keys() & (set(package["fixed_keys"].split()) - {row["removed_key"]}), set())
            if row["necessity"] == "GLOBALLY_FORCED":
                self.assertEqual(tuple(changes), (row["removed_key"],))
            for name, value in changes.items():
                key = self.keys[name]
                self.assertTrue(key.price)
                self.assertTrue(value >= 0 if row["mode"] == "OPEN" else key.low <= value <= key.high)
            claim = self.claims[row["broken_claim"]]
            values = {name: key.actual for name, key in self.keys.items()} | changes
            margin = direct_margin(self.forms[claim.model, "FULL"], values, self.keys, claim.price_key)
            self.assertEqual(margin, row["witness_margin_micro"])
            self.assertEqual(row["witness_status"], "VIOLATION" if margin < 0 else "PASS")
            self.assertNotEqual(row["witness_status"], row["saved_status"])
        for row in sizes.values():
            observed = sorted(x["removed_key"] for x in self.tables["deletions.csv"]
                              if (x["mode"], x["model"]) == (row["mode"], row["model"]))
            self.assertEqual(observed, row["fixed_keys"].split())
            for claim in self.claims.values():
                if row["model"] not in (claim.model, "ALL"):
                    continue
                values = {name: key.actual for name, key in self.keys.items()}
                for name, key in self.keys.items():
                    if not key.price or name in row["fixed_keys"].split():
                        continue
                    coefficient = claim.coefficients[name]
                    if coefficient > 0:
                        values[name] = 0 if row["mode"] == "OPEN" else key.low
                    elif coefficient < 0:
                        self.assertEqual(row["mode"], "BAND20")
                        values[name] = key.high
                self.assertGreaterEqual(
                    direct_margin(self.forms[claim.model, "FULL"], values, self.keys, claim.price_key), 0,
                )

    def test_all_norms_survive_unknown_rights_but_nav_is_an_interval(self):
        result = self.tables["rights.csv"]
        self.assertEqual(len(result), 69)
        self.assertTrue(all(row["status_with_all_rights_unknown"] == "PROVED" and row["min_rights"] == 0
                            for row in result))
        money = [row for row in self.tables["valuation.csv"] if row["basis"] == "ALL_PRICES_RIGHTS_UNKNOWN"]
        self.assertEqual([row["width_micro"] for row in money], [86_300_000, 23_750_000, 82_400_000])
        self.assertEqual([row["num_exact_nav_right_keys"] for row in money], [2, 1, 2])

    def test_one_outside_quote_invalidates_entire_band(self):
        key = next(key for key in self.keys.values() if key.symbol == "LNT" and key.price)
        self.assertTrue(all(form.coefficients[key.name] == 0 for form in self.forms.values()))
        changed = dict(self.keys)
        changed[key.name] = replace(key, actual=key.low - 1)
        tables = calculate(changed, self.forms)
        for name in ("packages.csv", "margins.csv"):
            band = [row for row in tables[name] if row["mode"] == "BAND20"]
            self.assertTrue(band and all(row["status"] == "INCOMPATIBLE" and row["min_prices"] is None
                                         for row in band))
            self.assertTrue(all(row["incompatible_keys"] == key.name for row in band))

    def test_missing_and_changed_input_fail_closed(self):
        with TemporaryDirectory() as work:
            root = Path(work).resolve()
            with self.assertRaises(InputError) as missing:
                load(root)
            self.assertEqual(missing.exception.status, "UNKNOWN")
            handoff = root / HANDOFF
            handoff.parent.mkdir(parents=True)
            handoff.write_bytes(b"changed")
            with self.assertRaises(InputError) as changed:
                load(root)
            self.assertEqual(changed.exception.status, "STOP")

    def test_artifact_bytes_and_operational_statuses(self):
        output = HERE / "output"
        receipt = json.loads((output / "receipt.json").read_bytes())
        self.assertEqual((receipt["submission"], receipt["S09_M2"], receipt["real_event_coverage"]),
                         ("STOP", "STOP", "UNKNOWN"))
        self.assertEqual(receipt["output_rows"], {name: len(rows) for name, rows in self.tables.items()})
        with TemporaryDirectory() as tmp:
            result = Path(tmp) / "out"
            write_outputs(result, self.tables, receipt)
            self.assertEqual({p.name for p in result.iterdir()}, {p.name for p in output.iterdir()})
            for path in result.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
