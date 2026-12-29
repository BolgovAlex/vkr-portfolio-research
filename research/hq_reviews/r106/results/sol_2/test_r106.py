import copy
import csv
from fractions import Fraction
import inspect
import json
from pathlib import Path
import tempfile
import unittest

import historical
import position
import run
import study


REPO = Path(__file__).resolve().parents[5]


def small_problem():
    return dict(nav=588_000_000, opening=500_000_000, rows={
        "held_outside": dict(old=1, mark=800, sent=0, limit=None),
        "B": dict(old=4, mark=1500, sent=-4, limit=1498),
        "A": dict(old=2, mark=1000, sent=3, limit=1003),
    })


class PositionTest(unittest.TestCase):
    def reject(self, expected, *args):
        with self.assertRaises(ValueError) as error:
            position.position(*args)
        self.assertEqual(str(error.exception), expected)

    def test_partial_execution_both_ways_with_improvement_and_no_mutation(self):
        problem = small_problem()
        before = copy.deepcopy(problem)
        filled, prices = {"B": -1, "A": 2}, {"B": 1503, "A": 1001}
        self.assertEqual(list(inspect.signature(position.position).parameters), ["problem", "filled", "prices"])
        result = position.position(problem, filled, prices)
        self.assertEqual(result, dict(cash=479_973_994, sales=15_025_491, fee=10_515, slippage=-10_000,
                                      stock=93_000_000, nav=587_999_485, s80=3_773_995_880,
                                      s10=137_999_485, issue="B"))
        self.assertEqual(result["nav"], result["cash"] + result["sales"] + result["stock"])
        self.assertEqual(result["nav"], problem["nav"] - result["fee"] - result["slippage"])
        self.assertEqual((problem, filled, prices), (before, {"B": -1, "A": 2}, {"B": 1503, "A": 1001}))

    def test_requires_prices_only_on_nonzero_fills(self):
        problem = small_problem()
        self.assertEqual(position.position(problem, {}, {})["nav"], problem["nav"])
        sale = position.position(problem, {"B": -1}, {"B": 1498})
        self.assertEqual(sale, dict(cash=500_000_000, sales=14_975_506, fee=4494, slippage=20_000,
                                    stock=73_000_000, nav=587_975_506, s80=3_973_804_048,
                                    s10=137_975_506, issue="B"))
        self.reject("UNKNOWN prices/B", problem, {"B": -1}, {})
        self.reject("UNKNOWN prices/B", problem, {"B": -1}, {"B": None})
        self.reject("STOP prices/A", problem, {"B": -1}, {"B": 1498, "A": 1002})
        self.reject("STOP filled/B", problem, {"B": 0}, {})

    def test_limit_sign_volume_and_types(self):
        problem = small_problem()
        for filled, prices, error in (
            ({"B": -5}, {"B": 1498}, "STOP filled/B"),
            ({"B": 1}, {"B": 1498}, "STOP filled/B"),
            ({"A": 4}, {"A": 1003}, "STOP filled/A"),
            ({"A": True}, {"A": 1003}, "STOP filled/A"),
            ({"A": 1}, {"A": 1004}, "STOP prices/A"),
            ({"A": 1}, {"A": 1003.0}, "STOP prices/A"),
            ({"B": -1}, {"B": 1497}, "STOP prices/B"),
            ({"B": -1}, {"B": 0}, "STOP prices/B"),
        ):
            with self.subTest(filled=filled, prices=prices):
                self.reject(error, problem, filled, prices)
        for key, field, value, error in (
            ("B", "sent", -5, "STOP rows/B/sent"),
            ("A", "mark", True, "STOP rows/A/mark"),
            ("A", "limit", None, "UNKNOWN rows/A/limit"),
            ("A", "limit", 999, "STOP rows/A/limit"),
            ("B", "limit", 1501, "STOP rows/B/limit"),
            ("held_outside", "limit", 0, "STOP rows/held_outside/limit"),
        ):
            with self.subTest(key=key, field=field):
                changed = small_problem()
                changed["rows"][key][field] = value
                self.reject(error, changed, {}, {})

    def test_reserve_cannot_use_prospective_sale_even_with_zero_fill(self):
        problem = small_problem()
        problem.update(nav=98_000_000, opening=10_000_000)
        self.reject("STOP problem/reserve", problem, {}, {})
        self.reject("STOP problem/nav", {**small_problem(), "nav": 588_000_001}, {}, {})
        problem["rows"]["A"]["sent"] = 1
        problem["opening"] = 1003 * 10_003
        problem["nav"] = problem["opening"] + 88_000_000
        result = position.position(problem, {"A": 1, "B": -1}, {"A": 1003, "B": 1498})
        self.assertEqual(result["cash"], 0)
        self.assertEqual(result["sales"], 14_975_506)

    def test_exact_zero_limits_and_tie_use_lexical_key(self):
        problem = dict(nav=1_000_000, opening=200_000, rows={
            f"K{i}": dict(old=1, mark=10, sent=0, limit=None) for i in reversed(range(8))
        })
        result = position.position(problem, {}, {})
        self.assertEqual((result["s80"], result["s10"], result["issue"]), (0, 0, "K0"))
        self.assertTrue(study.feasible(result))
        other = position.position({**problem, "opening": 199_999, "nav": 999_999}, {}, {})
        self.assertEqual((other["s80"], other["s10"]), (-8, -1))
        self.assertFalse(study.feasible(other))


class ResultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.account, cls.metrics, cls.annual, cls.runs, cls.summary = run.calculate(REPO)

    def test_grid_and_all_results_reconcile_with_control_nav(self):
        self.assertEqual(len(self.account), 7200)
        self.assertEqual(set(row["case"] for row in self.account), {"NONE", "SELL", "BUY", "ALL"})
        self.assertEqual(len({(row["model"], row["step"]) for row in self.account}), 1800)
        before = {(row["model"], row["step"]): row["nav"] for row in self.account if row["case"] == "NONE"}
        for row in self.account:
            nav = before[row["model"], row["step"]]
            self.assertEqual(row["nav"], row["cash"] + row["sales"] + row["stock"])
            self.assertEqual(row["nav"], nav - row["fee"] - row["slippage"])
            self.assertEqual(row["s80"], 8 * row["nav"] - 10 * row["stock"])

    def test_isolated_saved_problem_matches_panel_and_no_price_for_other_orders(self):
        packets = run.read_test(REPO / run.TASK / "shared")
        model, step, problem, _ = next(entry for entry in packets if entry[:2] == ("H", 1))
        rows = study.evaluations(problem, position.position)
        saved = {row["case"]: row for row in self.account if (row["model"], row["step"]) == (model, step)}
        self.assertEqual({key: dict(model=model, step=step, case=key, **value) for key, value in rows.items()}, saved)
        self.assertNotEqual(rows["BUY"]["sales"], rows["ALL"]["sales"])
        self.assertEqual(rows["BUY"]["cash"], rows["ALL"]["cash"])
        self.assertTrue(study.feasible(rows["ALL"]))
        self.assertFalse(study.feasible(rows["BUY"]))

    def test_published_counts_and_concentration_damage_on_unsold_issue(self):
        counts = self.summary["test"]["counts"]
        for model, all_ok, none_ok, buy_bad, sell_bad, miss in (
            ("H", 152, 137, 152, 22, 66), ("B", 164, 168, 164, 23, 85), ("M", 600, 460, 597, 0, 0),
        ):
            row = counts[model]
            self.assertEqual(tuple(row[name] for name in (
                "all_ok", "none_ok", "buy_bad_when_all_ok", "sell_other_when_none_ok", "one_missing_sale_when_all_ok",
            )), (all_ok, none_ok, buy_bad, sell_bad, miss))
        sell = self.summary["test"]["witnesses"]["H"]["sell_other_when_none_ok"]
        self.assertEqual((sell["step"], sell["issue"], sell["issue_before"], sell["issue_after"]),
                         (115, "T232", 27_504_890, -18_345_824))
        self.assertEqual(sell["none"]["nav"] - sell["sell"]["nav"], sell["sell"]["fee"] + sell["sell"]["slippage"])

    def test_one_missing_sale_witness_reduces_the_lot_by_one(self):
        witness = self.summary["test"]["witnesses"]["H"]["one_missing_sale_breach10"]
        packet = next(row for row in run.read_test(REPO / run.TASK / "shared") if row[:2] == ("H", witness["step"]))
        problem = packet[2]
        self.assertEqual(problem["rows"]["T002"]["sent"], -12)
        self.assertEqual(witness["filled"]["T002"], -11)
        self.assertEqual(set(witness["prices"]), set(witness["filled"]))
        self.assertEqual(position.position(problem, witness["filled"], witness["prices"]), witness["result"])
        self.assertEqual(witness["all"]["s10"], 6_296_022)
        self.assertEqual(witness["result"]["s10"], -78_801_425)
        self.assertGreater(witness["result"]["s80"], 0)

    def test_ratio_reporting_uses_package_nav_and_exact_half_rounding(self):
        self.assertEqual(study.decimal(Fraction(3, 200_000), 5), "0.00002")
        self.assertEqual(study.decimal(Fraction(-3, 200_000), 5), "-0.00002")
        row = next(res for res in self.metrics if res["model"] == "H" and res["case"] == "ALL")
        self.assertEqual((row["fee_usd_sum"], row["slippage_usd_sum"]), ("16366.156587", "47088.370000"))
        self.assertEqual((row["fee_bp_mean"], row["slippage_bp_mean"]), ("1.574418", "4.521840"))

    def test_calendar_full_zero_partial_and_end_run(self):
        months = {f"2019-{i:02d}": dict(mask=1, h60=None, x60=0, single=0) for i in range(1, 13)}
        months.update({f"2020-{i:02d}": dict(mask=int(i > 1), h60=None, x60=16, single=None)
                       for i in range(1, 13)})
        months.update({f"2021-{i:02d}": dict(mask=1, h60=16, x60=16, single=16) for i in range(1, 13)})
        annual = historical.annual(months, 2019, 2021)
        full_zero, partial, missing = annual[0], annual[3], annual[2]
        self.assertEqual((full_zero["x60_year_status"], full_zero["x60_full_year_min"],
                          full_zero["x60_ge8_months"]), ("FULL", 0, 0))
        self.assertEqual((partial["x60_year_status"], partial["x60_full_year_min"], partial["x60_monthly_min"],
                          partial["x60_ge16_months"]), ("PARTIAL", None, 16, 11))
        self.assertEqual((missing["single_known_months"], missing["single_ge8_months"]), (0, None))
        results = historical.consecutive(annual, (2019,), 2021)
        x60_16 = [row for row in results if row["series"] == "x60" and row["threshold"] == 16]
        self.assertEqual([(row["scope"], row["ending_years"]) for row in x60_16], [("ALL", 2), ("MASK", 1)])

    def test_archive_uses_return_months_thresholds_and_actual_denominators(self):
        self.assertEqual(len(self.annual), 100)
        self.assertEqual(len(self.runs), 80)
        self.assertEqual(self.summary["archive"]["h60_unknown_months"], 38)
        result = {(row["from_year"], row["scope"], row["series"], row["threshold"]): row for row in self.runs}
        self.assertEqual(result[1972, "ALL", "x60", 250]["ending_years"], 47)
        self.assertEqual(result[1972, "ALL", "x60", 400]["longest_years"], 24)
        self.assertEqual(result[1972, "ALL", "single", 250]["ending_years"], 11)
        row = result[1972, "MASK", "x60", 250]
        self.assertEqual((row["calendar_months"], row["in_scope_months"], row["unknown_years"],
                          row["partial_years"], row["longest_years"]), (600, 311, 24, 1, 25))
        self.assertEqual(result[1997, "MASK", "single", 250]["in_scope_months"], 300)
        partial = next(row for row in self.annual if row["year"] == 1996 and row["scope"] == "MASK")
        self.assertEqual((partial["in_scope_months"], partial["x60_monthly_min"], partial["x60_full_year_min"]),
                         (11, 461, None))

    def test_outputs_have_contract_fields_and_preserve_limits_of_use(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            run.build(REPO, path)
            with (path / "account.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.reader(file)
                self.assertEqual(next(reader),
                                 ["model", "step", "case", "cash", "sales", "fee", "slippage",
                                  "stock", "nav", "s80", "s10", "issue"])
                self.assertEqual(sum(1 for _ in reader), 7200)
            summary = json.loads((path / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["market_admission"], summary["market_result"], summary["confirmed_market_years"]),
                             ("STOP", "UNKNOWN", 0))
