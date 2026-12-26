"""Проверки закрытых интервалов, денежного учета и артефактов R51"""

from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r51.results.sol_1.exposure import action, exposure_rows, mark_state
from research.hq_reviews.r51.results.sol_1.inputs import DATES, FIRST, HANDOFF, LAST, MODELS, InputError, Position, load
from research.hq_reviews.r51.results.sol_1.limits import Constraint, ordered_effect, solve, strictly_positive
from research.hq_reviews.r51.results.sol_1.run import write_outputs
from research.hq_reviews.r51.results.sol_1.study import calculate, scale_row


def rule(sid, intercept, slope):
    return Constraint("H", FIRST, "10", sid, sid, intercept, slope)


class AffineTests(unittest.TestCase):
    def test_closed_boundaries_and_negative_effect(self):
        bound = solve([rule("L", -1, 2), rule("U", 3, -4), rule("LT", -2, 4)])
        self.assertEqual(bound.label, "[1/2,3/4]")
        self.assertEqual(bound.lower, (f"H@{FIRST}:L", f"H@{FIRST}:LT"))
        self.assertEqual(strictly_positive(4, bound), "[1/2,3/4]")
        self.assertEqual(strictly_positive(-4, bound), "EMPTY")
        self.assertEqual(ordered_effect(-4, bound), (-3, -2, Fraction(3, 4), Fraction(1, 2)))
        self.assertEqual(strictly_positive(4, solve([])), "(0,1]")
        self.assertEqual(strictly_positive(4, solve([rule("P", 0, -1)])), "EMPTY")

    def test_empty_domains_have_concrete_witnesses(self):
        cases = [
            ([rule("L", -3, 4), rule("U", 1, -2)], "LOW_ABOVE_HIGH", Fraction(3, 4), Fraction(-1, 2)),
            ([rule("F", -5, 0)], "NEGATIVE_CONSTANT", Fraction(0), Fraction(-5)),
            ([rule("L", -2, 1)], "LOW_ABOVE_HIGH", Fraction(1), Fraction(-1)),
        ]
        for conditions, cause, x, lhs in cases:
            with self.subTest(cause=cause, x=x):
                result = solve(conditions)
                self.assertEqual(result.label, "EMPTY")
                self.assertEqual(ordered_effect(10, result), (None, None, None, None))
                row = scale_row("BOTH_DAYS", "H", None, result, {item.key: item for item in conditions})
                self.assertEqual((row["reason"], row["witness_x"], row["witness_lhs_micro"]), (cause, x, lhs))

    def test_mark_to_market_and_fee_with_two_independent_legs(self):
        positions = dict(X=Position("X", "X", False, 2, -2, 100, 50, 10_000),
                         Y=Position("Y", "Y", True, 1, 1, 500, 400, 20_000))
        rates = {"X": 200_000, "Y": 0}
        old = mark_state(positions, rates, 100_000_000, LAST, "OLD")
        forced = mark_state(positions, rates, 100_000_000, LAST, "EXIT")
        full = mark_state(positions, rates, 100_000_000, LAST, "FULL")
        self.assertEqual([state.nav for state in (old, forced, full)], [98_400_000, 98_990_000, 97_970_000])
        self.assertEqual([state.equity for state in (old, forced, full)], [5_000_000, 4_000_000, 8_000_000])
        self.assertEqual(mark_state(positions, rates, 100_000_000, FIRST, "FULL").nav, 99_970_000)


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.positions, cls.levels, cls.rates = load(ROOT)
        cls.tables = calculate(cls.positions, cls.levels, cls.rates)

    def test_full_reconciles_and_active_zero_is_a_policy_sale(self):
        scenarios = self.tables["exposure.csv"]
        self.assertEqual(len(scenarios), 18)
        for row in scenarios:
            if row["variant"] == "FULL":
                accepted = self.levels[row["model"], row["date"]]
                self.assertEqual((row["nav_micro"], row["equity_micro"]), (accepted.nav, accepted.equity))
        self.assertEqual(len(self.tables["actions.csv"]), 66)
        boost = {item.symbol: item for item in self.positions["B"].values()}
        for ticker in ("COST", "D", "PEP"):
            self.assertEqual((boost[ticker].after, action(boost[ticker])), (0, "ACTIVE_SELL"))
        self.assertEqual((boost["AEP"].after, action(boost["AEP"])), (0, "REQUIRED_EXIT"))
        self.assertEqual((boost["ED"].after, action(boost["ED"])), (0, "ZERO"))
        for model in MODELS:
            delta = {(row["action"]): row["terminal_gain_micro"]
                     for row in self.tables["action_totals.csv"] if row["model"] == model}
            f = {row["variant"]: row["nav_micro"] for row in scenarios if row["model"] == model and row["date"] == LAST}
            self.assertEqual(delta["REQUIRED_EXIT"], f["EXIT"] - f["OLD"])
            self.assertEqual(delta["ACTIVE_SELL"] + delta["BUY"], f["FULL"] - f["EXIT"])

    def test_rights_from_after_close_include_zero_rows_and_exact_last_day(self):
        by_symbol = {p.symbol: self.rates[p.sid] for p in self.positions["M"].values()}
        self.assertEqual(by_symbol["FE"], 390_000)
        self.assertEqual(by_symbol["LMT"], 2_400_000)
        self.assertEqual(by_symbol["ED"], 765_000)
        self.assertEqual((by_symbol["LNT"], by_symbol["PAYX"]), (0, 0))

    def test_common_boundary_with_direct_nav_denominators(self):
        common = next(row for row in self.tables["scale.csv"] if row["domain"] == "ALL_BOOKS_BOTH_DAYS")
        bound = common["lower"]
        self.assertEqual((bound, common["upper"]), (Fraction(1773574138, 1909267147), 1))
        self.assertEqual(common["lower_constraints"], f"B@{FIRST}:CUSIP.760759100")
        _, states = exposure_rows(self.positions, self.levels, self.rates)
        for model in MODELS:
            for day in DATES:
                exit_state, full_state = (states[model, day, variant] for variant in ("EXIT", "FULL"))
                for x in (bound, (bound + 1) / 2, 1):
                    nav = (1 - x) * exit_state.nav + x * full_state.nav
                    values = {sid: (1 - x) * value + x * full_state.values[sid]
                              for sid, value in exit_state.values.items()}
                    self.assertLessEqual(Fraction(sum(values.values()), nav), Fraction(4, 5))
                    self.assertLessEqual(Fraction(max(values.values()), nav), Fraction(1, 10))
        exit_b, full_b = (states["B", FIRST, variant] for variant in ("EXIT", "FULL"))
        sid = "CUSIP.760759100"
        for x, equality in ((bound, True), (Fraction(9, 10), False)):
            nav = (1 - x) * exit_b.nav + x * full_b.nav
            rsg = (1 - x) * exit_b.values[sid] + x * full_b.values[sid]
            slack = Fraction(nav, 10) - rsg
            self.assertEqual(slack, 0 if equality else Fraction(-552337057, 50))

    def test_effects_on_each_book_and_pairs_with_one_coefficient(self):
        rows = self.tables["effects.csv"]
        common = {(row["model"], row["pair"]): row for row in rows if row["domain"] == "ALL_BOOKS_BOTH_DAYS"}
        self.assertEqual(len(common), 6)
        self.assertEqual(len(rows), 24)
        self.assertEqual(common["B", None]["gain_high_micro"], 197_954_294)
        self.assertEqual(common["H", None]["gain_low_micro"], -1_803_298_181)
        self.assertEqual(common["M", None]["gain_low_micro"], -1_791_337_167)
        for left, right in (("B", "H"), ("H", "M"), ("B", "M")):
            row = common[None, f"{left}-{right}"]
            l = common[left, None]["unconstrained_gain_at_one_micro"]
            r = common[right, None]["unconstrained_gain_at_one_micro"]
            self.assertEqual(row["gain_low_micro"], row["x_at_gain_low"] * (l - r))
            self.assertEqual(row["gain_high_micro"], row["x_at_gain_high"] * (l - r))
        self.assertEqual(common["H", None]["strictly_positive_usd"], "EMPTY")
        self.assertEqual(common["B", None]["strictly_positive_usd"], common["B", None]["interval"])
        self.assertEqual(common["M", None]["strictly_positive_usd"], "EMPTY")
        hm = next(row for row in rows if row["domain"] == "PAIR_BOTH_DAYS" and row["pair"] == "H-M")
        self.assertEqual((hm["interval"], hm["gain_high_micro"]), ("[0,1]", 0))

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
        self.assertEqual((receipt["submission"], receipt["S09_M2"], receipt["real_execution"]),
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
