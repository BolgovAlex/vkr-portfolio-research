"""Авторские проверки уровней, дат, денежной сверки и автономной выдачи"""

import csv
from copy import deepcopy
from fractions import Fraction
from html.parser import HTMLParser
import json
from shutil import copyfile
from pathlib import Path
import tempfile
import unittest

import run
from study import CASES, MODELS, YEARS, analyze, drawdown, ladder, read_archive


ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / "research/hq_reviews/r99/shared"


class LadderTest(unittest.TestCase):
    def test_exact_cost_is_direct_sum_of_individual_level_shifts(self):
        for price in (100, 9999, 10001, 287870):
            for depth in (1, 150, 1000, 2879, 6000):
                for qty in (-17, -4, 1, 4, 17):
                    with self.subTest(price=price, depth=depth, qty=qty):
                        side = 1 if qty > 0 else -1
                        slots = depth * 100 // price
                        limit = 100_000_000 if qty > 0 else 1
                        status, reason, extra, worst = ladder(qty, price, limit, depth)
                        if slots == 0:
                            self.assertEqual((status, reason, extra, worst), ("FAIL", "NO_SHARE", None, None))
                            continue
                        step = (price + 9999) // 10000
                        shifts = [(share // slots) * step for share in range(abs(qty))]
                        self.assertEqual(worst, price + side * shifts[-1])
                        self.assertEqual(extra, sum(shifts)*(10_000+3*side))

    def test_sell_boundary_and_missing_fields(self):
        self.assertEqual(ladder(-4, 287870, 262088, 2878), ("FAIL", "NO_SHARE", None, None))
        self.assertEqual(ladder(-4, 287870, 287783, 2879), ("PASS", None, 1_739_478, 287783))
        self.assertEqual(ladder(-4, 287870, 287784, 2879), ("FAIL", "LIMIT", None, 287783))
        self.assertEqual(ladder(-4, 287870, None, 2879), ("UNKNOWN", "MISSING_LIMIT", None, 287783))
        self.assertEqual(ladder(-4, None, 1, 2879), ("UNKNOWN", "MISSING_FILL", None, None))

    def test_drawdown_starts_at_initial_nav(self):
        self.assertEqual(drawdown([100, 90, 120, 110]), "1/10")
        self.assertEqual(drawdown([100, 101]), "0")


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read_archive(SHARED)

    def test_conditional_full_level_and_control_points_agree_with_frontier(self):
        for year in YEARS:
            full = analyze(self.data, year, "FULL")
            for row in full["records"].values():
                self.assertEqual(row["base_nav_micro"], row["nav_micro"])
                self.assertEqual(row["base_dd"], row["dd"])
                self.assertEqual(row["buy_extra_micro"], 0)
                self.assertEqual(row["sell_extra_micro"], 0)
            for name in CASES:
                case = analyze(self.data, year, name)
                frontier = next(r for (ref, lo), r in self.data.frontier.items()
                                if ref == year and lo <= case["x"] <= int(r["x_hi"]))
                expected = frontier["status"] == "PASS" and case["y"] >= int(frontier["y_min"])
                self.assertEqual(case["first_block"] is None, expected, (year, name))

    def test_equal_below_windows_and_reasons(self):
        expected = {"2019": (252, 60, "2019-03-29", "CASH"), "2020": (253, 125, "2020-07-01", "EXECUTION"),
                    "2021": (252, 229, "2021-11-30", "CASH")}
        for year, (whole, clipped, stop, phase) in expected.items():
            equal, below = (analyze(self.data, year, case) for case in ("EQUAL", "BELOW"))
            self.assertEqual((equal["transitions"], below["transitions"], below["first_block"]), (whole, clipped, stop))
            self.assertEqual({reason["check"] for reason in below["reasons"]}, {phase})
            self.assertTrue(all(rows[-1]["date"] < stop for rows in below["series"].values()))
        self.assertEqual({r["model"] for r in analyze(self.data, "2020", "BELOW")["reasons"]}, set(MODELS))

    def test_sale_expense_moves_from_sales_to_cash_and_keeps_rights_marks_and_total(self):
        case = analyze(self.data, "2019", "EQUAL")
        timeline = {row["date"]: row for row in case["series"]["B"]}
        old, new = (timeline[day] for day in ("2019-02-01", "2019-02-06"))
        self.assertEqual(old["pending_sell_extra_micro"], 21_173_646)
        self.assertEqual(old["settled_sell_extra_micro"], 0)
        self.assertEqual(old["base_sales_micro"] - old["sales_micro"], 21_173_646)
        self.assertEqual(new["pending_sell_extra_micro"], 0)
        self.assertEqual(new["settled_sell_extra_micro"], 21_173_646)
        self.assertEqual(new["base_cash_micro"] - new["cash_micro"], new["buy_extra_micro"] + 21_173_646)
        for series in case["series"].values():
            for row in series:
                self.assertEqual(row["rights_micro"], row["base_rights_micro"])
                self.assertEqual(row["stocks_micro"], row["base_stocks_micro"])
                self.assertEqual(row["nav_micro"], row["base_nav_micro"]-row["buy_extra_micro"]-row["sell_extra_micro"])
                self.assertEqual(row["nav_micro"], sum(row[k] for k in ("cash_micro", "sales_micro", "rights_micro", "stocks_micro")))

    def test_below_same_date_difference_excludes_lost_horizon(self):
        eq = analyze(self.data, "2019", "EQUAL")
        bl = analyze(self.data, "2019", "BELOW")
        rows = {r["model"]: r for r in run.boundary_rows(eq, bl)}
        row = rows["M"]
        self.assertEqual(row["through"], "2019-03-28")
        self.assertEqual(row["lost_transitions"], 192)
        self.assertEqual(row["depth_delta_micro"], -60_018)
        self.assertEqual(row["below_nav_micro"] - row["equal_nav_micro"], -60_018)
        self.assertNotEqual(row["equal_nav_micro"], eq["records"]["M"]["nav_micro"])
        self.assertGreater(Fraction(row["below_dd"]), 0)

    def test_proven_sale_zero_missing_prevents_allocation_at_confirmation_date(self):
        data = deepcopy(self.data)
        data.packets[("2019", "B", 2)]["first_zero"] = ""
        case = analyze(data, "2019", "EQUAL")
        self.assertEqual(case["first_block"], "2019-02-06")
        self.assertEqual(case["through"], "2019-02-05")
        self.assertEqual([(r["model"], r["status"], r["code"]) for r in case["reasons"]],
                         [("B", "UNKNOWN", "SALE_ALLOCATION_UNKNOWN")])

    def test_recorded_field_unknown_stops_at_execution_and_keeps_other_failures(self):
        data = deepcopy(self.data)
        key = ("2021", "H", 1)
        data.orders[key][0]["limit_cents"] = ""
        case = analyze(data, "2021", "FULL")
        self.assertEqual(case["first_block"], "2021-01-04")
        self.assertEqual(case["transitions"], 0)
        self.assertEqual(case["status"], "UNKNOWN")
        self.assertEqual(case["records"], dict.fromkeys(MODELS))
        self.assertEqual(case["reasons"][0]["code"], "MISSING_LIMIT")
        data.orders[key][0]["price_cents"] = ""
        mixed = analyze(data, "2021", "D100")
        self.assertEqual(mixed["first_block"], "2021-01-04")
        self.assertEqual({r["status"] for r in mixed["reasons"]}, {"FAIL", "UNKNOWN"})
        self.assertEqual(run.compact(mixed)["barrier_status"], "FAIL")

    def test_cash_missing_on_first_signal_preserves_unknown_and_other_years(self):
        data = deepcopy(self.data)
        data.packets[("2020", "B", 1)]["cash_micro"] = ""
        k = analyze(data, "2020", "EQUAL")
        self.assertEqual((k["status"], k["through"], k["first_block"], k["transitions"]), ("UNKNOWN", None, "2019-12-31", 0))
        self.assertEqual(k["reasons"][0]["code"], "CASH_UNCONFIRMED")
        self.assertIsNone(k["reasons"][0]["slack_micro"])
        self.assertEqual(analyze(self.data, "2019", "EQUAL"), analyze(data, "2019", "EQUAL"))


class DemoParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_payload = False
        self.payload = []
        self.network = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "script" and values.get("id") == "r99-data":
            self.in_payload = True
        self.network.extend(values[key] for key in ("src", "href") if key in values)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_payload = False

    def handle_data(self, data):
        if self.in_payload:
            self.payload.append(data)


class OutputTest(unittest.TestCase):
    def test_csv_and_demo_match_for_all_30_cases_and_empty_cases_have_no_curve(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "output"
            run.run(ROOT, output)
            with (output / "prefix.csv").open(newline="", encoding="utf-8") as stream:
                prefix = list(csv.DictReader(stream))
            with (output / "daily.csv").open(newline="", encoding="utf-8") as stream:
                daily = list(csv.DictReader(stream))
            demo = DemoParser()
            demo.feed((output / "demo.html").read_text(encoding="utf-8"))
            result = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(len(prefix), 90)
        self.assertEqual(len(daily), 16107)
        self.assertEqual(len({(r["year"],r["case"],r["model"],r["date"]) for r in daily}), len(daily))
        self.assertEqual(demo.network, [])
        payload = json.loads("".join(demo.payload))
        self.assertEqual(result["market"]["status"], "STOP")
        self.assertEqual(result["coverage"]["2020"], dict(submitted=465, recorded=442))
        for row in prefix:
            scenario = payload["display"][row["year"]]["cases"][row["case"]]
            model = row["model"]
            self.assertEqual(scenario["through"], row["through"])
            self.assertEqual(scenario["status"], row["status"])
            graph = scenario["curves"][model]
            if scenario["status"] == "OK":
                self.assertEqual(graph[-1], [int(row["base_nav_micro"]),int(row["nav_micro"])])
                self.assertEqual(len(graph), int(row["transitions"])+1)
            else:
                self.assertEqual(graph, [])
                self.assertEqual([row["nav_micro"],row["dd"]], ["",""])


    def test_empty_cash_in_csv_survives_full_build_with_unknown_start(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            shared = root / "research/hq_reviews/r99/shared"
            shared.mkdir(parents=True)
            for name in ("days.csv","frontier.csv","orders.csv","points.csv","years.csv"):
                copyfile(SHARED / name, shared / name)
            with (SHARED / "packets.csv").open(newline="", encoding="utf-8") as stream:
                packets = list(csv.DictReader(stream))
            for row in packets:
                if (row["year"], row["model"], row["month"]) == ("2020", "B", "1"):
                    row.update(prior_status="UNKNOWN", cash_micro="")
            run.write_csv(shared / "packets.csv", packets)
            result = root / "result"
            run.run(root, result)
            app = DemoParser()
            app.feed((result / "demo.html").read_text(encoding="utf-8"))
            data = json.loads("".join(app.payload))
        empty = data["display"]["2020"]["cases"]["EQUAL"]
        self.assertEqual(empty["status"], "UNKNOWN")
        self.assertEqual(empty["transitions"], 0)
        self.assertIsNone(empty["through"])
        self.assertIsNone(empty["reasons"][0]["slack_micro"])
        self.assertEqual(empty["curves"], dict.fromkeys(MODELS, []))
        self.assertEqual(data["display"]["2019"]["cases"]["EQUAL"]["transitions"], 252)


    def test_conflicting_recorded_quote_stops_that_year_without_imputed_price(self):
        with tempfile.TemporaryDirectory() as work:
            shared = Path(work)
            for name in ("days.csv","frontier.csv","packets.csv","points.csv","years.csv"):
                copyfile(SHARED / name, shared / name)
            with (SHARED / "orders.csv").open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            seen = set()
            for row in rows:
                if row["year"] == "2019" and row["status"] == "RECORDED":
                    key = (row["execution"], row["security_id"])
                    if key in seen:
                        row["price_cents"] = str(int(row["price_cents"]) + 1)
                        break
                    seen.add(key)
            else:
                self.fail("В архиве отсутствует общий выпуск для пробы")
            run.write_csv(shared / "orders.csv", rows)
            data = read_archive(shared)
        rejected = analyze(data, "2019", "EQUAL")
        self.assertEqual(rejected["status"], "UNKNOWN")
        self.assertEqual(rejected["transitions"], 0)
        self.assertEqual(rejected["reasons"][0]["code"], "PRICE_CONFLICT")
        self.assertEqual(run.compact(rejected)["barrier_status"], "STOP")
        self.assertEqual(analyze(data, "2020", "EQUAL")["transitions"],253)


if __name__ == "__main__":
    unittest.main()
