"""Авторские проверки целой границы, неизвестности и двухбумажной сетки"""

from collections import Counter
from fractions import Fraction as Q
from itertools import combinations
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from inputs import KEY, MANIFEST, REFERENCE, InputError, read_inputs, read_rows
from limits import BP, INITIAL_CENTS, UNKNOWN, Issue, analyze, prepare, quantity_bound, scan_grid, snapshot
from report import summary
from tables import all_tables, compare, comparison_counts, make_threshold_inputs


ROOT = Path(__file__).resolve().parents[5]


def issue(number: int, price: int = 130_000, rate: int | Q | None = 200) -> Issue:
    symbol = f"SYN_{number:02}"
    return Issue(("2021", "2021-11-30", "2021-12-09", symbol), symbol, Q(100_000),
                 Q(rate) if rate is not None else None, "SYNTHETIC", "SYNTHETIC", "UNKNOWN",
                 {"PREV": Q(100_000), "CANDIDATE": Q(price)})


class FormulaTests(unittest.TestCase):
    def test_exact_equality_and_neighboring_lots(self):
        model = prepare((issue(1),), "CANDIDATE")
        bound = quantity_bound(model, 0, (0,))
        self.assertEqual((bound.coefficient, bound.rhs, bound.raw_max, bound.maximum),
                         (1_250_000, 10_000_000, 8, 8))
        sizes = [(q,) for q in (7, 8, 9)]
        left, at, right = (snapshot(model, q) for q in sizes)
        assert left is not None and at is not None and right is not None
        self.assertEqual(10 * at.stocks[0], at.nav)
        self.assertEqual((left.current_mask, at.current_mask, right.current_mask), (0, 0, 1))

    def test_unbounded_formula_still_has_initial_cap(self):
        row = issue(1, price=100_000, rate=10_001)
        model = prepare((row,), "CANDIDATE")
        bound = quantity_bound(model, 0, (0,))
        self.assertIsNone(bound.raw_max)
        self.assertEqual(bound.maximum, row.initial_max)
        self.assertLessEqual(bound.coefficient, 0)
        at_cap = snapshot(model, (row.initial_max,))
        assert at_cap is not None
        self.assertEqual(at_cap.current_mask, 0)

    def test_unknown_only_blocks_positive_quantity(self):
        model = prepare((issue(1, rate=None), issue(2)), "CANDIDATE")
        independent = snapshot(model, (0, 1))
        assert independent is not None
        self.assertEqual(independent.rights[0], 0)
        self.assertEqual(independent.nav, model.start + 50_000 * model.scale)
        self.assertIsNone(snapshot(model, (1, 0)))
        self.assertIsNone(snapshot(model, (1, 1)))
        unknown = quantity_bound(model, 0, (0, 0))
        self.assertIsNone(unknown.maximum)
        self.assertTrue(unknown.zero_known)
        other_unknown = quantity_bound(model, 1, (1, 0))
        self.assertIsNone(other_unknown.rhs)
        self.assertFalse(other_unknown.zero_known)

    def test_adjusted_price_and_right_cancel_once(self):
        model = prepare((issue(1, rate=Q("0.415")),), "PREV_EX")
        marked = snapshot(model, (8,))
        assert marked is not None
        self.assertEqual(marked.nav, model.start)
        self.assertEqual(model.usd(marked.rights[0]), 8 * Q("0.415"))
        self.assertEqual(model.usd(marked.stocks[0]), 8 * (1000 - Q("0.415")))

    def test_nonpositive_adjustment_and_missing_method(self):
        row = issue(1, rate=1000)
        model = prepare((row,), "PREV_EX")
        self.assertEqual(model.marks[0].reason, "NONPOSITIVE_ADJUSTED_PRICE")
        self.assertIsNone(snapshot(model, (1,)))
        self.assertIsNotNone(snapshot(model, (0,)))
        model_missing = prepare((row,), "MED5")
        self.assertEqual(model_missing.marks[0].reason, "PRICE_UNKNOWN")
        self.assertEqual(scan_grid(model_missing, ((0,), (1,))).states, (0, UNKNOWN))

    def test_maximum_usd_and_bp_can_have_different_witnesses(self):
        model = prepare((issue(1, price=200_000, rate=3000), issue(2, price=160_000, rate=Q("0.01"))), "CANDIDATE")
        sample = scan_grid(model, ((0, 0), (0, 10), (10, 0)))
        self.assertEqual(sample.max_bp.quantities, (0, 10))
        self.assertEqual(sample.max_usd.quantities, (10, 0))
        self.assertEqual(sample.excess_usd(), 6000)

    def test_overlap_distinguishes_both_issues_from_one(self):
        counts = comparison_counts(Counter({(3, 3): 5, (1, 2): 4, (1, 0): 2, (0, 2): 1, (UNKNOWN, 1): 3,
                                            (UNKNOWN, UNKNOWN): 1, (0, 0): 10}))
        self.assertEqual((counts["both_breached"], counts["same_breaching_issues"],
                          counts["both_issues_breached_in_both"]), (9, 5, 5))
        self.assertEqual((counts["different_limit_answer"], counts["one_unknown"], counts["both_unknown"]), (3, 3, 1))
        self.assertEqual(counts["initial"], counts["both_known"] + counts["one_unknown"] + counts["both_unknown"])

    def test_duplicate_key_cannot_expand_join(self):
        raw = b"year,signal,date,security_id\n2021,2021-11-30,2021-12-09,SYN\n2021,2021-11-30,2021-12-09,SYN\n"
        with self.assertRaisesRegex(InputError, "повтор ключа"):
            read_rows(raw, KEY, REFERENCE)

    def test_missing_manifest_records_stop(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            script = Path(__file__).with_name("run.py").resolve()
            check = subprocess.run([sys.executable, "-I", "-B", str(script), temp, str(output)],
                                   check=False, capture_output=True, text=True)
            self.assertEqual(check.returncode, 1)
            saved = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["status"], saved["source"]), ("STOP", str(MANIFEST)))


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.issues, cls.hashes = read_inputs(ROOT)
        cls.days = analyze(cls.issues)
        cls.pair = next(day for day in cls.days if day.key[2] == "2021-12-09")

    def test_known_and_unknown_rates(self):
        self.assertEqual((len(self.issues), len(self.days)), (20, 19))
        self.assertEqual([row.symbol for row in self.issues if row.model_rate_usd is None], ["MRK", "T", "O"])
        for day in self.days:
            for result in day.methods:
                self.assertEqual(len(result.states), len(day.grid))
                self.assertEqual(result.known, len(day.grid) - result.states.count(UNKNOWN))
                if day.issues[0].model_rate_usd is None:
                    self.assertEqual(result.known, 1)
                    self.assertEqual(result.states[0], 0)

    def test_exhaustive_pair_and_floor_agree_for_every_composition(self):
        pair = self.pair
        self.assertEqual([row.initial_max for row in pair.issues], [342, 72])
        self.assertEqual(len(pair.grid), 25_039)
        self.assertEqual([row.model_rate_usd for row in pair.issues], [Q("0.415"), Q("0.55")])
        for result in pair.methods:
            ceilings = [[quantity_bound(result.model, i, q).maximum for q in make_threshold_inputs(pair, i)]
                        for i in range(2)]
            self.assertTrue(all(maximum is not None for ceiling in ceilings for maximum in ceiling))
            for (ppl, wmt), state in zip(pair.grid, result.states, strict=True):
                max_ppl, max_wmt = ceilings[0][wmt], ceilings[1][ppl]
                assert max_ppl is not None and max_wmt is not None
                self.assertEqual(state, int(ppl > max_ppl) + 2 * int(wmt > max_wmt))
            self.assertEqual((result.known, result.breaches, result.both_breached), (25_039, 0, 0))
        for first, second in combinations(pair.methods, 2):
            self.assertEqual(compare(first, second), {(0, 0): 25_039})

    def test_second_right_changes_formal_floor_and_old_nav_changes_answer(self):
        pair = self.pair
        mean = next(row for row in pair.methods if row.model.method == "MEAN5")
        wmt_right_effects = [
            (q, quantity_bound(mean.model, 0, (0, q))) for q in range(pair.issues[1].initial_max + 1)
        ]
        changes = [(q, bound) for q, bound in wmt_right_effects if bound.raw_max != bound.raw_without_other_right]
        self.assertEqual(len(changes), 9)
        self.assertTrue(all(bound.maximum == bound.without_other_right == 342 for _, bound in changes))
        peers = next(row for row in pair.methods if row.model.method == "PEERS")
        self.assertEqual((peers.old_only, peers.new_only), (73, 0))
        example = peers.denominator_example
        assert example is not None
        self.assertEqual(example.quantities, (342, 0))
        self.assertEqual((example.marked.old_mask, example.marked.current_mask), (1, 0))
        self.assertEqual(peers.model.usd(example.marked.stocks[0]), Q("10000.54788678"))
        self.assertGreater(Q(BP * example.marked.stocks[0], peers.model.start), 1000)
        self.assertLess(Q(BP * example.marked.stocks[0], example.marked.nav), 1000)

    def test_single_issue_method_switch_and_extrema(self):
        nee = next(day for day in self.days if day.key[2] == "2019-05-31")
        rates = {row.model.method: row for row in nee.methods}
        self.assertEqual(quantity_bound(rates["MEAN5"].model, 0, (0,)).maximum, 49)
        self.assertEqual(rates["MEAN5"].max_bp.quantities, (50,))
        self.assertEqual(comparison_counts(compare(rates["CANDIDATE"], rates["MEAN5"]))["only_second_breached"], 1)
        self.assertEqual(comparison_counts(compare(rates["MEAN5"], rates["MED5"]))["both_breached"], 1)
        payload = summary(self.issues, self.days, self.hashes)
        self.assertEqual(payload["peaks"]["bp"]["date"], "2021-10-07")
        self.assertEqual(payload["peaks"]["bp"]["method"], "PEERS")
        self.assertEqual(payload["peaks"]["bp"]["value"], "5.671560")
        self.assertEqual(payload["previous_nav_usd"], INITIAL_CENTS // 100)

    def test_output_shapes_and_order(self):
        sizes = {"limits": (133, 4), "quotes": (140, 5), "thresholds": (3038, 7),
                 "method_pairs": (399, 5), "paired_states": (525, 7), "witnesses": (None, 7)}
        for name, columns, items in all_tables(self.days):
            with self.subTest(name=name):
                data = list(items)
                count, prefix = sizes[name]
                if name == "thresholds":
                    keys = [(*row[:5], row[7]) for row in data]
                else:
                    keys = [row[:prefix] for row in data]
                self.assertTrue(all(len(row) == len(columns) for row in data))
                self.assertEqual(keys, sorted(set(keys)))
                if count is not None:
                    self.assertEqual(len(data), count)
                if name == "limits":
                    self.assertEqual(columns[3:10],
                                     ("method", "initial", "known", "breached", "unknown", "max_excess_bp", "max_excess_usd"))


if __name__ == "__main__":
    unittest.main()
