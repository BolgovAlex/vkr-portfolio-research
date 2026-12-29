"""Авторские проверки общего календаря, точной просадки и автономной выдачи"""

import csv
from dataclasses import replace
from fractions import Fraction
from html.parser import HTMLParser
import json
from pathlib import Path
import tempfile
import unittest

import run
from study import MODELS, RATES, START_NAV, YEARS, analyze, common_domain, metrics, read_archive, validate


ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / "research/hq_reviews/r98/shared"


class MetricsTest(unittest.TestCase):
    def test_equal_depth_uses_earliest_trough_and_then_earliest_peak(self):
        dates = [f"2020-01-0{i}" for i in range(1, 7)]
        result = metrics(dates, [100, 100, 75, 120, 90, 110])
        self.assertEqual(result["drawdown"], "1/4")
        self.assertEqual(result["peak"], dates[0])
        self.assertEqual(result["trough"], dates[2])
        self.assertEqual(result["delta_nav_micro"], 10)

    def test_start_is_eligible_for_peak_and_no_transition_has_no_metric(self):
        dates = ["2019-12-31", "2020-01-02", "2020-01-03"]
        result = metrics(dates, [100, 95, 98])
        self.assertEqual(result["peak"], dates[0])
        self.assertEqual(result["trough"], dates[1])
        self.assertEqual(result["drawdown"], "1/20")
        self.assertIsNone(metrics(dates[:1], [START_NAV]))


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read_archive(SHARED)

    def test_whole_year_domain_and_zero_slippage_control(self):
        bounds = {"2019": "10000/7189", "2020": "1000/323", "2021": "3750/967"}
        for year in YEARS:
            with self.subTest(year=year):
                self.assertEqual(common_domain(self.data, year)["last_bp"], bounds[year])
                control = analyze(self.data, year, 0)
                self.assertEqual(control["through"], f"{year}-12-31")
                self.assertEqual(control["transitions"], control["total_transitions"])
                for model in MODELS:
                    book = control["books"][model]
                    self.assertEqual(book["base"], book["full_base"])
                    self.assertEqual(book["adjusted"], book["base"])

    def test_cash_event_excludes_signal_and_lists_all_reasons(self):
        case = analyze(self.data, "2019", 10)
        self.assertEqual(case["first_block_date"], "2019-03-29")
        self.assertEqual(case["through"], "2019-03-28")
        self.assertEqual(case["transitions"], 60)
        self.assertEqual([(r["model"], r["check"], r["status"]) for r in case["reasons"]],
                         [("B", "CASH", "FAIL"), ("M", "CASH", "FAIL")])

    def test_execution_event_excludes_first_close_and_leaves_comparison_unknown(self):
        case = analyze(self.data, "2021", 200)
        self.assertEqual(case["first_block_date"], "2021-01-04")
        self.assertEqual(case["through"], "2020-12-31")
        self.assertEqual(case["transitions"], 0)
        self.assertEqual(case["status"], "UNKNOWN")
        self.assertEqual([(r["model"], r["check"]) for r in case["reasons"]], [("H", "LIMIT"), ("M", "LIMIT")])
        self.assertIsNone(case["books"]["H"]["adjusted"])
        self.assertEqual(case["books"]["H"]["path_nav"], [])

    def test_unknown_dated_event_precedes_later_established_fail(self):
        controls = dict(self.data.controls)
        key = ("2020", "B", 2, 10)
        controls[key] = dict(controls[key], limit_status="UNKNOWN")
        data = replace(self.data, controls=controls)
        validate(data)
        case = analyze(data, "2020", 10)
        self.assertEqual(case["first_block_date"], "2020-02-03")
        self.assertEqual(case["through"], "2020-01-31")
        self.assertEqual([(r["model"], r["check"], r["status"]) for r in case["reasons"]],
                         [("B", "LIMIT", "UNKNOWN")])

    def test_unknown_at_launch_has_no_end_date_or_created_point(self):
        controls = dict(self.data.controls)
        key = ("2020", "M", 1, 0)
        controls[key] = dict(controls[key], cash_status="UNKNOWN")
        case = analyze(replace(self.data, controls=controls), "2020", 0)
        self.assertEqual(case["first_block_date"], "2019-12-31")
        self.assertIsNone(case["through"])
        self.assertEqual(case["transitions"], 0)
        self.assertEqual(case["status"], "UNKNOWN")

    def test_cash_and_execution_same_date_preserve_all_kinds(self):
        controls = dict(self.data.controls)
        packets = dict(self.data.packets)
        first_h = ("2020", "H", 1)
        first_b = ("2020", "B", 1)
        controls[(*first_h, 0)] = dict(controls[(*first_h, 0)], limit_status="UNKNOWN")
        controls[(*first_b, 0)] = dict(controls[(*first_b, 0)], cash_status="UNKNOWN")
        # Чистый тест правила границы на двух событиях с одной датой
        packets[first_b] = dict(packets[first_b], signal=packets[first_h]["execution"])
        case = analyze(replace(self.data, controls=controls, packets=packets), "2020", 0)
        self.assertEqual(case["first_block_date"], "2020-01-02")
        self.assertEqual([r["check"] for r in case["reasons"]], ["LIMIT", "CASH"])

    def test_today_cost_applied_and_next_month_cost_excluded(self):
        case = analyze(self.data, "2020", 10)
        model = "B"
        book = case["books"][model]
        observed = [
            self.data.controls[("2020", model, m, 10)] for m in (1, 2, 3, 4)
        ]
        first = self.data.packets[("2020", model, 1)]["execution"]
        self.assertEqual(book["path_nav"][0], START_NAV)
        first_cost = int(observed[0]["buy_extra_micro"]) + int(observed[0]["sell_extra_micro"])
        self.assertEqual(book["path_nav"][1], int(self.data.days[("2020", model, first)]["nav_micro"]) - first_cost)
        self.assertEqual(sum(int(row["buy_extra_micro"]) + int(row["sell_extra_micro"]) for row in observed),
                         book["base"]["nav_micro"] - book["adjusted"]["nav_micro"])
        self.assertEqual(case["through"], "2020-04-29")
        effect = run.effects_row(case, model)
        self.assertEqual(effect["lost_transitions"], 171)
        self.assertEqual(effect["window_nav_effect_micro"], -9_442_617_839)
        self.assertEqual(effect["cost_nav_effect_micro"], -274_275_113)
        self.assertEqual(effect["full_base_nav_micro"] + effect["window_nav_effect_micro"]
                         + effect["cost_nav_effect_micro"], effect["nav_micro"])

    def test_nonpositive_computed_nav_stops_all_books_at_that_date(self):
        controls = dict(self.data.controls)
        key = ("2020", "H", 2, 10)
        controls[key] = dict(controls[key], buy_extra_micro=str(2 * START_NAV))
        case = analyze(replace(self.data, controls=controls), "2020", 10)
        self.assertEqual(case["first_block_date"], "2020-02-03")
        self.assertEqual(case["through"], "2020-01-31")
        self.assertEqual([(r["model"], r["check"], r["status"]) for r in case["reasons"]],
                         [("H", "NAV", "STOP")])
        self.assertTrue(all(value > 0 for b in case["books"].values() for value in b["path_nav"]))

    def test_archive_gap_is_not_relabelled_as_a_known_fill(self):
        first = analyze(self.data, "2019", 25)
        record = first["record_coverage"]
        self.assertEqual(record["missing_submissions"], 2)
        self.assertEqual(record["first_missing_date"], "2019-02-01")
        self.assertEqual(record["through"], "2019-01-31")
        self.assertEqual(first["through"], "2019-02-27")
        self.assertEqual(first["leaders"], {"full_base": ["H"], "base": ["M"], "adjusted": ["M"]})

    def test_bad_predecessor_total_rejected(self):
        controls = dict(self.data.controls)
        key = ("2020", "B", 2, 10)
        controls[key] = dict(controls[key], prior_micro="0")
        with self.assertRaisesRegex(ValueError, "cash"):
            validate(replace(self.data, controls=controls))


class DemoParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_payload = False
        self.payload = []
        self.network = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "script" and values.get("id") == "r98-data":
            self.in_payload = True
        self.network.extend(values[key] for key in ("src", "href") if key in values)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_payload = False

    def handle_data(self, data):
        if self.in_payload:
            self.payload.append(data)


class OutputTest(unittest.TestCase):
    def test_72_rows_exact_values_and_embedded_demo(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "result"
            run.run(ROOT, output)
            with (output / "prefix.csv").open(encoding="utf-8", newline="") as stream:
                prefix = list(csv.DictReader(stream))
            with (output / "effects.csv").open(encoding="utf-8", newline="") as stream:
                effects = list(csv.DictReader(stream))
            page = DemoParser()
            page.feed((output / "demo.html").read_text(encoding="utf-8"))
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(len(prefix), 72)
        self.assertEqual(len(effects), 72)
        self.assertEqual(len({(r["year"], r["model"], r["bp"]) for r in prefix}), 72)
        self.assertEqual(len([r for r in prefix if r["status"] == "UNKNOWN" and not r["nav_micro"]]), 3)
        self.assertEqual(summary["counts"], dict(cases=24, nonempty=23, full=6, shortened=17, empty=1, changed_leaders=0))
        self.assertEqual(page.network, [])
        payload = json.loads("".join(page.payload))
        self.assertEqual(payload["years"], list(YEARS))
        self.assertEqual(payload["rates"], list(RATES))
        for row in prefix:
            scenario = payload["cases"][row["year"]][row["bp"]]
            book = scenario["books"][row["model"]]
            self.assertEqual(scenario["through"], row["through"])
            self.assertEqual(scenario["status"], row["status"])
            if row["status"] == "OK":
                self.assertEqual(book["path_nav"][-1], int(row["nav_micro"]))
                self.assertEqual(len(book["path_nav"]), int(row["transitions"]) + 1)
                self.assertEqual(Fraction(row["drawdown"]), Fraction(book["adjusted"]["drawdown"]))
            else:
                self.assertEqual(book["path_nav"], [])


if __name__ == "__main__":
    unittest.main()
