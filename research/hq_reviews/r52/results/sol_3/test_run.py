import unittest

from run import (
    HERE, MODES, TARGETS, Form, Key, Sources, completion, conditional_substitutions,
    event_impacts, frontier_rows, known_price_reports, load_forms, load_keys, load_settlement,
    marginal_rows, prepare_problem, price_minimum, right_masks, subsets,
)

ROOT = HERE.parents[4]


class R52Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sources = Sources(ROOT)
        cls.keys = load_keys(sources)
        cls.forms = load_forms(sources, cls.keys)
        cls.settlement = load_settlement(sources, cls.keys, cls.forms)
        cls.rights = tuple(k for k in cls.keys if k.startswith("D:"))
        cls.masks = right_masks(cls.rights)
        cls.problems = {
            (mode, name): prepare_problem(name, mode, cls.forms[left].difference(cls.forms[right]), cls.keys)
            for mode in MODES
            for name, (left, right) in TARGETS.items()
        }

    def test_exact_minimum_and_ascii_first_match_price_subset_enumeration(self):
        for (mode, name), problem in self.problems.items():
            prices = tuple(k for k in self.keys if k.startswith("P:") and problem.form.coeffs[k] != 0)
            forced = tuple(k for k in prices if mode == "OPEN" and problem.form.coeffs[k] < 0)
            optional = tuple(k for k in prices if k not in forced)
            price_cases = []
            for group in subsets(optional):
                fixed = tuple(sorted((*forced, *group)))
                amount = problem.form.constant
                for k in prices:
                    item, coefficient = self.keys[k], problem.form.coeffs[k]
                    if k in fixed:
                        value = item.value
                    elif mode == "OPEN":
                        value = 0
                    else:
                        value = item.low if coefficient > 0 else item.high
                    amount += coefficient * value
                price_cases.append((len(fixed), fixed, amount))
            rights_parts = {}
            for rights in self.masks:
                rights_amount = sum(
                    problem.form.coeffs[k] * (self.keys[k].value if k in rights or problem.form.coeffs[k] < 0 else 0)
                    for k in self.rights
                )
                if rights_amount not in rights_parts:
                    rights_parts[rights_amount] = min(row for row in price_cases if row[2] + rights_amount > 0)
                count, fixed, amount = rights_parts[rights_amount]
                actual = price_minimum(problem, rights)
                self.assertEqual((len(actual.prices), actual.prices, actual.margin),
                                 (count, fixed, amount + rights_amount), (mode, name, rights))

    def test_frontier_lower_proofs_and_marginal_counts(self):
        expected = {"OPEN": (8, 9, 10, 11, 10), "BAND20": (5, 6, 5, 5, 5)}
        for mode, counts in expected.items():
            for name, count in zip(TARGETS, counts):
                p = self.problems[mode, name]
                answers = [price_minimum(p, rights) for rights in self.masks]
                self.assertEqual({len(result.prices) for result in answers}, {count})
                for row in frontier_rows(p, self.masks, answers):
                    self.assertEqual(row["min_prices"], count)
                    self.assertGreater(row["worst_margin_micro"], 0)
                    self.assertLessEqual(row["lower_realized_margin_micro"], 0)
                    self.assertGreater(row["all_prices_best_floor_micro"], 0)
                for row in marginal_rows(p, self.masks, answers):
                    self.assertEqual((row["min_price_saving"], row["max_price_saving"]), (0, 0))
                    self.assertEqual((row["comparable_backgrounds"], row["unlocked_backgrounds"]), (64, 0))

    def test_confirming_fe_can_replace_dte_for_given_quotes(self):
        p = self.problems["BAND20", "G_H"]
        row = next(r for r in conditional_substitutions(p) if r["symbol"] == "FE")
        self.assertEqual((row["min_prices_for_substitution"], row["prior_rights"], row["extra_price_symbol"]),
                         (5, "EMPTY", "DTE"))
        self.assertEqual((row["worst_before_micro"], row["worst_after_right_micro"],
                          row["worst_after_extra_price_micro"]), (-10_200_349, 329_651, 68_679_651))
        fixed = tuple(row["fixed_prices"].split())
        for new_rights, new_prices, target in (
            ((), fixed, -10_200_349),
            ((row["event_key"],), fixed, 329_651),
            ((), (*fixed, row["extra_price_key"]), 68_679_651),
        ):
            self.assertEqual(completion(p, new_rights, new_prices)["realized_margin_micro"], target)

    def test_known_prices_need_empty_set_and_separate_cash_from_open_rights(self):
        problems = {name: self.problems["OPEN", name] for name in TARGETS}
        rows, minimal, passes = known_price_reports(problems, self.masks)
        self.assertEqual(minimal, [0])
        self.assertTrue(all(passes))
        self.assertEqual(tuple(rows[0][f"{name}_worst_micro"] for name in TARGETS),
                         (2_224_641_413, 61_862_258, 1_876_069_651, 1_951_329_780, 1_874_183_820))
        impacts, _ = event_impacts(self.keys, self.forms, self.settlement, self.masks, minimal, passes)
        for symbol, model, variant, w, cash, opened in (
            ("COST", "B", "OLD", -22_100_000, -22_100_000, 0),
            ("COST", "B", "FULL", 0, 0, 0),
            ("FE", "H", "FULL", -68_250_000, 0, -68_250_000),
            ("JNJ", "B", "FULL", -23_750_000, 0, -23_750_000),
        ):
            row = next(r for r in impacts if (r["symbol"], r["model"], r["variant"]) == (symbol, model, variant))
            self.assertEqual((row["excluded_w_delta_micro"], row["excluded_cash_delta_micro"],
                              row["excluded_open_rights_delta_micro"]), (w, cash, opened))

    def test_equal_margin_and_lexicographic_choice(self):
        keys = {f"P:{c}": Key(c, c, "", amount, 0, amount) for c, amount in (("A", 5), ("B", 9), ("C", 10))}
        form = Form(-13, 11, dict.fromkeys(keys, 1))
        p = prepare_problem("TEST", "BAND20", form, keys)
        result = price_minimum(p, ())
        self.assertEqual((result.prices, result.margin), (("P:A", "P:B"), 1))
        keys = {"P:A": Key("A", "A", "", 10, 0, 10), "P:B": Key("B", "B", "", 1, 0, 1)}
        p = prepare_problem("TEST", "BAND20", Form(-10, 1, dict.fromkeys(keys, 1)), keys)
        self.assertEqual(price_minimum(p, ()).prices, ("P:A", "P:B"))

    def test_open_unbounded_witness_and_unlocking_an_impossible_result(self):
        key = {"P:A": Key("A", "A", "", 1, 0, 5)}
        p = prepare_problem("TEST", "OPEN", Form(20, 18, {"P:A": -2}), key)
        self.assertIsNone(p.price_floor((), ()))
        proof = completion(p, (), ())
        self.assertEqual((proof["unbounded_price_key"], proof["unbounded_price_cents"], proof["realized_margin_micro"]),
                         ("P:A", 10, 0))

        keys = {"D:A": Key("A", "A", "", 5, 0, 5), "P:A": Key("A", "A", "", 3, 0, 3)}
        p = prepare_problem("TEST", "BAND20", Form(-7, 1, dict.fromkeys(keys, 1)), keys)
        masks = right_masks(("D:A",))
        answers = [price_minimum(p, m) for m in masks]
        self.assertIsNone(answers[0])
        self.assertEqual(answers[1].prices, ("P:A",))
        row = marginal_rows(p, masks, answers)[0]
        self.assertEqual((row["comparable_backgrounds"], row["unlocked_backgrounds"]), (0, 1))
        low, high = frontier_rows(p, masks, answers)
        self.assertEqual((low["status"], low["all_prices_best_floor_micro"]), ("IMPOSSIBLE", -4))
        self.assertEqual((high["status"], high["lower_best_floor_micro"]), ("FOUND", -2))


if __name__ == "__main__":
    unittest.main()
