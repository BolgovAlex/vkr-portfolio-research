import copy
import csv
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

import run
import survival


REPO = Path(__file__).resolve().parents[5]


def counts(ym, return_month, widths):
    return {"ym": ym, "return_month": return_month, **{f"n{k}": n for k, n in zip(survival.DEPTHS, widths)}}


def terminal(ym, kept):
    return {"ym": ym, **{f"last{k}": n for k, n in zip(survival.DEPTHS, kept)}}


def control():
    return [counts("201912", "2020-01", (4, 3, 2, 1)), counts("202001", "2020-02", (5, 3, 2, 2))], [
        terminal("201912", (2, 2, 1, 1)), terminal("202001", (5, 3, 2, 2)),
    ]


class SurvivalTest(unittest.TestCase):
    def reject(self, expected, function, *args):
        with self.assertRaises(ValueError) as error:
            function(*args)
        self.assertEqual(str(error.exception), expected)

    def test_calendar_match_and_next_year_without_mutation(self):
        breadth, matched = control()
        saved = copy.deepcopy((breadth, matched))
        rows = survival.compare_months(breadth, matched)
        self.assertEqual(len(rows), 8)
        row = rows[0]
        self.assertEqual(row, dict(ym="201912", return_month="2020-01", depth=1, pairs=4, kept=2, lost=2))
        self.assertEqual((rows[3]["pairs"], rows[3]["kept"], rows[3]["lost"]), (1, 1, 0))
        self.assertEqual((breadth, matched), saved)
        self.assertTrue(all(row["lost"] == 0 for row in rows if row["ym"] == "202001"))

    def test_missing_month_and_field_remain_unknown(self):
        breadth, matched = control()
        self.reject("UNKNOWN terminal/202001", survival.compare_months, breadth, matched[:1])
        self.reject("UNKNOWN breadth/calendar", survival.compare_months, None, matched)
        self.reject("UNKNOWN terminal/201912/last12", survival.compare_months, breadth,
                    [{**matched[0], "last12": None}, matched[1]])
        self.reject("UNKNOWN breadth/202003/gap", survival.compare_months,
                    [breadth[0], {**breadth[1], "ym": "202003", "return_month": "2020-04"}], matched)

    def test_duplicate_order_and_wrong_endpoint_stop(self):
        breadth, matched = control()
        self.reject("STOP terminal/201912/order", survival.compare_months, breadth, [matched[0], *matched])
        self.reject("STOP breadth/201912/order", survival.compare_months, breadth[::-1], matched)
        self.reject("STOP breadth/201912/return_month", survival.compare_months,
                    [{**breadth[0], "return_month": "2019-12"}, breadth[1]], matched)
        self.reject("STOP terminal/202001/last1", survival.compare_months, breadth,
                    [matched[0], {**matched[1], "last1": 4}])

    def test_require_nesting_of_retained_and_discarded_counts(self):
        breadth, matched = control()
        self.reject("STOP nesting/201912/12", survival.compare_months, breadth,
                    [{**matched[0], "last1": 3, "last12": 1}, matched[1]])
        self.reject("STOP terminal/201912/last1", survival.compare_months, breadth,
                    [{**matched[0], "last1": 6}, matched[1]])
        self.reject("STOP breadth/201912/n1", survival.compare_months,
                    [{**breadth[0], "n1": True}, breadth[1]], matched)
        self.reject("STOP breadth/201912/n1", survival.compare_months,
                    [{**breadth[0], "n1": 4.0}, breadth[1]], matched)

    def test_monthly_mean_uses_known_nonzero_denominators(self):
        rows = [dict(pairs=10, kept=9, lost=1), dict(pairs=1, kept=0, lost=1), dict(pairs=0, kept=0, lost=0)]
        result = survival.loss_rates(rows)
        self.assertEqual(result["months"], 3)
        self.assertEqual(result["rate_months"], 2)
        self.assertEqual(result["loss_pair"], Fraction(2, 11))
        self.assertEqual(result["loss_month_mean"], Fraction(11, 20))
        self.assertEqual(result["difference"], Fraction(-81, 220))
        self.assertIsNone(survival.loss_rates(rows[-1:])["loss_pair"])
        self.assertIsNone(survival.loss_rates(rows[-1:])["loss_month_mean"])

    def test_local_integer_bounds_and_their_attainment(self):
        result = survival.account_bounds(10, 4, 8)
        self.assertEqual(result, dict(min_lost=4, max_lost=6))
        for lost in (4, 5, 6):
            portfolio = list(range(4, 4 + lost)) + list(range(8 - lost))
            self.assertEqual(len(set(portfolio)), 8)
            self.assertEqual(sum(issue >= 4 for issue in portfolio), lost)
        self.assertEqual(survival.account_bounds(10, 10, 8), dict(min_lost=0, max_lost=0))
        self.assertEqual(survival.account_bounds(10, 0, 8), dict(min_lost=8, max_lost=8))
        self.assertEqual(survival.account_bounds(0, 0, 0), dict(min_lost=0, max_lost=0))
        self.reject("UNKNOWN account/kept", survival.account_bounds, 10, None, 8)
        self.reject("STOP account/kept", survival.account_bounds, 10, 11, 8)
        self.reject("STOP account/size", survival.account_bounds, 10, 4, 11)

    def test_too_few_keys_stops_one_account_size_only(self):
        source = [dict(ym="202111", return_month="2021-12", depth=62, pairs=10, kept=10, lost=0)]
        rows, _ = run.portfolios(source, survival)
        self.assertEqual([(row["size"], row["status"], row["max_lost"]) for row in rows],
                         [(8, "OK", 0), (16, "STOP", None)])


class PublishedResultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary = run.calculate(REPO)

    def test_window_counts_and_terminal_definition_at_all_depths(self):
        self.assertEqual({name: len(rows) for name, rows in self.tables.items()}, {
            "months": 2400, "annual": 200, "survival": 16, "window_rates": 16,
            "cohorts": 4, "position_bounds": 1200,
        })
        rows = {(row["years"], row["depth"]): row for row in self.tables["survival"]}
        self.assertEqual(rows[25, 1], dict(years=25, depth=1, pairs=2_364_461, kept=1_195_892, lost=1_168_569))
        self.assertEqual(rows[25, 62], dict(years=25, depth=62, pairs=1_586_827, kept=854_735, lost=732_092))
        self.assertEqual(rows[50, 62]["lost"], 1_681_244)
        self.assertEqual(self.summary["calendar"], dict(signal_from="197112", signal_through="202111",
                         first_return_month="1972-01", last_return_month="2021-12", months=600))
        last = [row for row in self.tables["months"] if row["ym"] == "202111"]
        self.assertEqual([(row["depth"], row["pairs"], row["kept"]) for row in last],
                         [(1, 9444, 9444), (12, 7884, 7884), (61, 5569, 5569), (62, 5545, 5545)])

    def test_peak_year_and_window_rates_are_distinct(self):
        peak = self.summary["peak_year_gap"]
        self.assertEqual((peak["year"], peak["depth"], peak["difference_pp"], peak["rate_months"]),
                         (1973, 12, "0.183807", 12))
        row = next(row for row in self.tables["window_rates"] if (row["years"], row["depth"]) == (25, 1))
        self.assertEqual((row["loss_pair_pct"], row["loss_month_mean_pct"], row["difference_pp"]),
                         ("49.422215", "48.383107", "1.039108"))
        self.assertEqual((row["max_abs_gap_year"], row["max_abs_gap_pp"], row["difference_pp_at_peak"]),
                         (2021, "0.063770", "-0.063770"))
        self.assertEqual({row["months"] for row in self.tables["annual"]}, {12})

    def test_disjoint_partition_keeps_distinct_denominators_and_detects_conflict(self):
        row = self.tables["cohorts"][0]
        self.assertEqual((row["first_only"], row["last_only"], row["neither_end"], row["both_always"],
                          row["both_with_gaps"]), (7878, 7769, 6802, 1671, 4))
        self.assertEqual((row["unique_ids"], row["unique_absent_last"]), (24124, 14680))
        self.assertEqual((row["first_absent_last_pct"], row["unique_absent_last_pct"]), ("82.466241", "60.852263"))
        for row in self.tables["cohorts"]:
            parts = ("first_only", "last_only", "neither_end", "both_always", "both_with_gaps")
            self.assertEqual(sum(row[field] for field in parts), row["unique_ids"])
        months = [row for row in self.tables["months"] if row["depth"] == 1 and row["return_month"] >= "1997-01"]
        contradictory = dict(years=25, unique_ids=24124, always=1671, first=9553, last=9444, both_ends=1674)
        with self.assertRaisesRegex(ValueError, "^STOP window/25/ends$"):
            survival.key_partition(contradictory, months)

    def test_account_bounds_are_local_with_same_calendar_counts(self):
        samples = {row["size"]: row for row in self.summary["account_example"]}
        self.assertEqual((samples[16]["pairs"], samples[16]["kept"], samples[16]["lost"]), (4964, 1082, 3882))
        self.assertEqual([(row["min_lost"], row["max_lost"]) for row in samples.values()], [(0, 8), (0, 16)])
        by_size = {row["size"]: row for row in self.summary["account_windows"] if row["years"] == 25}
        self.assertEqual([by_size[k]["all_loss_possible"] for k in (8, 16)], [299, 297])
        self.assertTrue(all(row["zero_loss_possible"] == 300 for row in by_size.values()))
        self.assertTrue(all(row["no_loss_guaranteed"] == 1 for row in by_size.values()))

    def test_outputs_contain_exact_contract_and_publish_stop_unknown(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            run.build(REPO, path)
            with (path / "survival.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.reader(file)
                self.assertEqual(next(reader), ["years", "depth", "pairs", "kept", "lost"])
                self.assertEqual(sum(1 for _ in reader), 16)
            summary = json.loads((path / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["source_end_date_assumption"], summary["market_admission"],
                              summary["market_result"], summary["monetary_loss"]),
                             ("STOP", "STOP", "UNKNOWN", "UNKNOWN"))
