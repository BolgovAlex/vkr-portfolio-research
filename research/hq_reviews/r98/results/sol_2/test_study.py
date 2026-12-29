"""Авторские проверки общего календаря, точной просадки и автономной выдачи"""

import csv
from dataclasses import replace
from fractions import Fraction
from html.parser import HTMLParser
import json
from shutil import copyfile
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


    def test_numeric_cash_status_requires_a_known_slack(self):
        for rate in (0, 10):
            key = ("2020", "B", 5, rate)
            controls = self.data.controls | {key: dict(self.data.controls[key], slack_micro="")}
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, "cash_status"):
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


    def variant_with_unknown_cash(self, work, month):
        root = Path(work)
        shared = root / "research/hq_reviews/r98/shared"
        shared.mkdir(parents=True)
        for name in ("days.csv", "domain.csv", "years.csv"):
            copyfile(SHARED / name, shared / name)
        for name in ("packets.csv", "controls.csv"):
            with (SHARED / name).open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            for row in rows:
                if (row["year"], row["model"], int(row["month"])) == ("2020", "B", month):
                    if name == "packets.csv":
                        row["prior_status"] = "UNKNOWN"
                    else:
                        row.update(cash_status="UNKNOWN", slack_micro="")
            run.write_csv(shared / name, rows)
        return root

    def read_variant_outputs(self, work, month):
        root = self.variant_with_unknown_cash(work, month)
        output = root / "result"
        run.run(root, output)
        with (output / "prefix.csv").open(encoding="utf-8", newline="") as stream:
            prefix = list(csv.DictReader(stream))
        summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        page = DemoParser()
        page.feed((output / "demo.html").read_text(encoding="utf-8"))
        payload = json.loads("".join(page.payload))
        text = (output / "section.md").read_text(encoding="utf-8")
        return prefix, summary, payload, text

    def test_unsettled_april_cash_cuts_prefix_without_poisoning_other_years_or_resuming(self):
        with tempfile.TemporaryDirectory() as work:
            prefix, summary, payload, text = self.read_variant_outputs(work, month=5)
        untouched = read_archive(SHARED)
        expected_reason = dict(model="B", check="CASH", status="UNKNOWN", slack_micro=None, prior_status="UNKNOWN")
        self.assertEqual(len(prefix), 72)
        for rate in (0, 1, 10, 25):
            with self.subTest(rate=rate):
                case = payload["cases"]["2020"][str(rate)]
                self.assertEqual(case["first_block_date"], "2020-04-30")
                self.assertEqual(case["through"], "2020-04-29")
                self.assertEqual(case["reasons"], [expected_reason])
                self.assertEqual(case["transitions"], 82)
                self.assertTrue(all(len(book["path_nav"]) == 83 for book in case["books"].values()))
                rows = [r for r in prefix if r["year"] == "2020" and int(r["bp"]) == rate]
                self.assertEqual([(r["through"], r["reason"]) for r in rows], [("2020-04-29", "B/CASH/UNKNOWN")] * 3)
        for case in summary["cases"]:
            if case["year"] != "2020":
                self.assertEqual(case, run.compact(analyze(untouched, case["year"], case["bp"])))
        self.assertEqual(untouched.controls[("2020", "B", 6, 0)]["cash_status"], "PASS")
        self.assertIn("2020-04-30 - B/CASH/UNKNOWN", text)

    def test_unknown_cash_on_first_signal_builds_empty_comparison_and_demo(self):
        with tempfile.TemporaryDirectory() as work:
            prefix, summary, payload, text = self.read_variant_outputs(work, month=1)
        for case in payload["cases"]["2020"].values():
            self.assertEqual(case["status"], "UNKNOWN")
            self.assertEqual(case["first_block_date"], "2019-12-31")
            self.assertIsNone(case["through"])
            self.assertEqual(case["transitions"], 0)
            self.assertIsNone(case["reasons"][0]["slack_micro"])
            for book in case["books"].values():
                self.assertEqual(book["path_nav"], [])
                self.assertIsNone(book["adjusted"])
                self.assertIsNone(book["base"])
        for row in prefix:
            if row["year"] == "2020":
                self.assertEqual(row["reason"], "B/CASH/UNKNOWN")
                self.assertEqual([row[key] for key in ("through", "nav_micro", "drawdown", "log_bp")], [""] * 4)
        self.assertEqual(summary["counts"]["empty"], 9)
        self.assertIn("общих переходов нет, сравнение UNKNOWN", text)


if __name__ == "__main__":
    unittest.main()
