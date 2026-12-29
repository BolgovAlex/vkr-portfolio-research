"""Авторские проверки исходных границ, точных формул и контракта выдачи"""

import csv
import json
import shutil
import unittest
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

from measure import blocks, direction, log_bp, month_comparison, same_start_bounds, threshold
from months import F, MODES, build
from run import BASE, FLIP_COLUMNS, MANIFEST, MONTHS, PANEL_COLUMNS, PATHS, collect, main, read_months, verify


ROOT = Path(__file__).resolve().parents[5]


class MoneyDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = read_months(ROOT / MONTHS)
        cls.bounds, cls.transitions, cls.anomalies = build(cls.rows)
        cls.tables, cls.summary = collect(cls.rows)

    def publication(self, year, pair):
        return next(r for r in self.tables["panel"] if (r["year"], r["pair"]) == (year, pair))

    @staticmethod
    def edit(rows, year, model, number, field, value):
        row = next(r for r in rows if (r["year"], r["model"], int(r["month"])) == (year, model, number))
        row[field] = value

    def test_pinned_input_and_same_calendar(self):
        self.assertEqual(verify(ROOT)["base_commit"], BASE)
        self.assertEqual(len(self.rows), 108)
        self.assertEqual(len(self.bounds), 117)
        self.assertFalse(self.anomalies)
        self.assertEqual(self.summary["known_compositions"], 117)
        for year in ("2019", "2020", "2021"):
            grids = [[self.bounds[year, book, i].date.value for i in range(13)] for book in ("H", "B", "M")]
            self.assertEqual(grids[0], grids[1])
            self.assertEqual(grids[1], grids[2])
            self.assertEqual(grids[0][-1], f"{year}-12-31")
        self.assertEqual(self.bounds["2019", "B", 12].date, self.bounds["2020", "B", 0].date)
        self.assertNotEqual(self.bounds["2019", "B", 12].values, self.bounds["2020", "B", 0].values)

    def test_pinned_exact_zero_and_missing_cash_status(self):
        self.assertEqual(self.summary["zero_sales_boundaries"], 117)
        self.assertEqual(self.summary["positive_rights_boundaries"], 99)
        self.assertEqual(self.summary["zero_interactions"], 117)
        self.assertEqual(self.summary["scope"]["funds_available_at"], "UNKNOWN")
        self.assertEqual(self.summary["scope"]["market_replay"], "STOP")
        for r in self.tables["panel"]:
            self.assertEqual(r["full_annual_ratio_q"], r["no_sales_annual_ratio_q"])
            self.assertEqual(r["no_rights_annual_ratio_q"], r["neither_annual_ratio_q"])

    def test_exact_annual_ratio_from_source_endpoints(self):
        for row in self.tables["panel"]:
            with self.subTest(year=row["year"], pair=row["pair"]):
                year, left, right = row["year"], *row["pair"].split("-")
                last = {r["model"]: r for r in self.rows if r["year"] == year and r["month"] == "12"}
                for mode in MODES:
                    def terminal(book):
                        nav = F(last[book]["end_nav_usd"])
                        if mode in ("no_rights", "neither"):
                            nav -= F(last[book]["end_dividend_receivables_usd"])
                        if mode in ("no_sales", "neither"):
                            nav -= F(last[book]["end_unsettled_sales_usd"])
                        return nav
                    self.assertEqual(row[f"{mode}_annual_ratio_q"], terminal(left) / terminal(right))
                    factors = (m["diff_q"] for m in self.tables["pair_months"]
                               if (m["year"], m["pair"], m["mode"]) == (year, row["pair"], mode))
                    self.assertEqual(prod(factors), terminal(left) / terminal(right))
        self.assertEqual(self.summary["annual_sign_changes"], {"changed": 0, "known": 9})
        self.assertEqual(self.summary["annual_threshold_changes"], {"changed": 0, "known": 9})

    def test_exact_effect_thresholds_at_equality(self):
        self.assertEqual(threshold(F(201, 200)), "AT_POSITIVE_THRESHOLD")
        self.assertEqual(threshold(F(200, 201)), "AT_NEGATIVE_THRESHOLD")
        self.assertEqual(threshold(F(201, 200) - F(1, 10**55)), "BETWEEN_THRESHOLDS")
        self.assertEqual(threshold(F(200, 201) - F(1, 10**55)), "BELOW_NEGATIVE_THRESHOLD")
        self.assertEqual(direction(F(1)), "0")
        self.assertGreater(log_bp(F(1) + F(1, 10**85)), 0)

    def test_five_flips_and_dated_example(self):
        flips = {(a["year"], a["pair"], a["month"]) for a in self.tables["sign_changes"]}
        self.assertEqual(flips, {("2020", "B-M", 1), ("2020", "B-H", 1), ("2020", "H-M", 8),
                                 ("2021", "B-M", 2), ("2021", "B-H", 2)})
        self.assertEqual(len(self.tables["sign_changes"]), 10)
        self.assertTrue(all((a["full_sign"], a["alternative_sign"]) == ("-", "+")
                            for a in self.tables["sign_changes"]))
        row = self.summary["largest_month_transfer"]
        self.assertEqual((row["year"], row["pair"], row["start"], row["end"]),
                         ("2019", "B-H", "2019-11-29", "2019-12-31"))
        self.assertEqual(row["start_effect_q"] * row["end_effect_q"], row["shift_q"])
        self.assertEqual(f"{row['shift_bp']:.6f}", "-42.433592")
        self.assertEqual(f"{row['annual_shift_total_bp']:.6f}", "-9.155662")
        nov_b = next(b for b in row["book_inputs"] if (b["date"], b["model"]) == ("2019-11-29", "B"))
        self.assertEqual(nov_b["dividend_receivables_usd"], F("45.875"))

    def test_repeated_and_opposite_extrema_exact(self):
        r = month_comparison(self.bounds, self.transitions, "2020", "B", "M")
        _, _, products, shifts = blocks(r)
        by_kind = {d["starts"]: d for d in same_start_bounds(r["key"], shifts, r["totals"])
                   if d["mode"] == "no_rights"}
        full, alt = products["full"], products["no_rights"]
        k = [a.value / b.value for a, b in zip(alt, full, strict=True)]
        all_rows = by_kind["ALL"]
        self.assertEqual(all_rows["combinations"], 144)
        self.assertEqual(by_kind["DISTINCT"]["combinations"], 132)
        self.assertEqual(by_kind["REPEATED"]["combinations"], 12)
        self.assertEqual(by_kind["OPPOSITE"]["combinations"], 12)
        self.assertEqual(all_rows["low_delta_mean_q"], min(k)**2)
        self.assertEqual(all_rows["high_delta_mean_q"], max(k)**2)
        self.assertEqual((all_rows["low_start_1"], all_rows["low_start_2"]), (4, 4))
        self.assertEqual((all_rows["high_start_1"], all_rows["high_start_2"]), (10, 10))
        self.assertEqual(by_kind["DISTINCT"]["low_delta_mean_q"], prod(sorted(k)[:2]))
        annual = r["totals"]["no_rights"].value / r["totals"]["full"].value
        self.assertEqual(by_kind["OPPOSITE"]["low_delta_mean_q"], annual)
        self.assertEqual(by_kind["OPPOSITE"]["high_delta_mean_q"], annual)
        self.assertEqual(annual, k[0] * k[6])

    def test_wrapped_block_uses_same_year_and_year_edge_factor(self):
        r = month_comparison(self.bounds, self.transitions, "2020", "B", "H")
        sums, edges, products, _ = blocks(r)
        row = next(a for a in edges if a["start_index"] == 11 and a["mode"] == "no_rights")
        self.assertEqual((row["first_month"], row["last_month"]), (12, 5))
        self.assertEqual((row["wrap_exit_date"], row["wrap_entry_date"]), ("2020-12-31", "2019-12-31"))
        self.assertEqual(products["no_rights"][11].value,
                         prod(r["monthly"]["no_rights"][i].value for i in (11, 0, 1, 2, 3, 4)))
        self.assertEqual(row["block_shift_sum_q"],
                         row["start_effect_q"] * row["end_effect_q"] * row["wrap_effect_q"])
        self.assertEqual(len(sums), 48)
        self.assertEqual(len(edges), 36)

    def test_equal_year_means_use_exact_product_only_for_summary(self):
        a = next(r for r in self.tables["equal_year_means"] if (r["pair"], r["mode"]) == ("B-M", "full"))
        ratios = [self.publication(y, "B-M")["full_annual_ratio_q"] for y in ("2019", "2020", "2021")]
        self.assertEqual(a["lowest_year_mean_q"], min(ratios))
        self.assertEqual(a["highest_year_mean_q"], max(ratios))
        self.assertEqual(a["equal_year_mean_bp"], log_bp(prod(ratios), 36))

    def test_nonzero_sales_and_rights_joint_effect(self):
        rows = [r.copy() for r in self.rows]
        old = self.bounds["2020", "B", 2].amounts
        for month, side in ((2, "end"), (3, "start")):
            self.edit(rows, "2020", "B", month, f"{side}_unsettled_sales_usd", "200")
            self.edit(rows, "2020", "B", month, f"{side}_settled_cash_usd", str(old["settled_cash"].value - 200))
        b, t, _ = build(rows)
        r = month_comparison(b, t, "2020", "B", "M")
        local = [event for event in r["changes"] if event["mode"] == "interaction"]
        v, rights = (old[k].value for k in ("nav", "dividend_receivables"))
        self.assertGreater(rights, 0)
        joint = v * (v - rights - 200) / ((v - rights) * (v - 200))
        self.assertLess(joint, 1)
        self.assertEqual(local[1]["shift_q"], joint)
        self.assertEqual(local[2]["shift_q"], 1 / joint)
        self.assertEqual(prod(k["shift_q"] for k in local), 1)

    def test_invalid_component_keeps_known_nominal_and_other_pair(self):
        rows = [r.copy() for r in self.rows]
        for n, side in ((2, "end"), (3, "start")):
            self.edit(rows, "2020", "B", n, f"{side}_dividend_receivables_usd", "UNKNOWN")
        b, t, _ = build(rows)
        broken = month_comparison(b, t, "2020", "B", "H")
        self.assertEqual(broken["annual"]["status"], "UNKNOWN")
        self.assertEqual(broken["annual"]["full_annual_ratio_q"],
                         self.publication("2020", "B-H")["full_annual_ratio_q"])
        self.assertEqual(broken["annual"]["no_rights_known_months"], 10)
        self.assertIsNone(broken["annual"]["no_rights_bp"])
        intact = month_comparison(b, t, "2020", "H", "M")
        self.assertEqual(intact["annual"]["status"], "OK")

    def test_duplicate_boundary_copy_and_different_counts_stop_affected_rows(self):
        rows = [r.copy() for r in self.rows]
        self.edit(rows, "2021", "B", 2, "end_dividend_receivables_usd", "2222")
        self.edit(rows, "2021", "B", 4, "transitions", "22")
        b, t, _ = build(rows)
        out = month_comparison(b, t, "2021", "B", "M")
        self.assertEqual(out["monthly"]["no_rights"][1].status, "STOP")
        self.assertEqual(out["monthly"]["no_rights"][2].status, "STOP")
        self.assertEqual(out["monthly"]["full"][1].status, "OK")
        self.assertIn("BOOK_TRANSITION_COUNTS_DIFFER", out["monthly"]["full"][3].reason)

    def test_nonpositive_adjustment_blocks_only_affected_definition(self):
        rows = [r.copy() for r in self.rows]
        for n, side in ((1, "end"), (2, "start")):
            nav = self.bounds["2020", "B", 1].amounts["nav"].value
            self.edit(rows, "2020", "B", n, f"{side}_dividend_receivables_usd", str(nav / 2))
            self.edit(rows, "2020", "B", n, f"{side}_unsettled_sales_usd", str(nav / 2))
            self.edit(rows, "2020", "B", n, f"{side}_settled_cash_usd", "0")
            self.edit(rows, "2020", "B", n, f"{side}_marked_positions_usd", "0")
        b, t, _ = build(rows)
        summary = month_comparison(b, t, "2020", "B", "M")["annual"]
        self.assertIsNone(summary["neither_annual_ratio_q"])
        self.assertIn("NONPOSITIVE_ADJUSTED_VALUE", summary["reason"])
        self.assertIsNotNone(summary["full_annual_ratio_q"])
        self.assertIsNotNone(summary["no_rights_annual_ratio_q"])
        self.assertIsNotNone(summary["no_sales_annual_ratio_q"])

    def test_missing_month_and_wrong_convention_identity_remain_unknown(self):
        rows = [r.copy() for r in self.rows if (r["year"], r["model"], r["month"]) != ("2020", "B", "10")]
        for n, side in ((5, "end"), (6, "start")):
            self.edit(rows, "2020", "H", n, f"{side}_dividend_receivables_usd", "7")
        b, t, _ = build(rows)
        m1 = month_comparison(b, t, "2020", "B", "M")
        self.assertIn("MISSING_MONTH_ROW", m1["annual"]["reason"])
        self.assertEqual(m1["annual"]["status"], "UNKNOWN")
        self.assertIsNone(m1["annual"]["full_annual_ratio_q"])
        m2 = month_comparison(b, t, "2020", "H", "M")
        self.assertIn("UNVERIFIED_NAV_COMPONENTS", m2["annual"]["reason"])
        self.assertIsNotNone(m2["annual"]["full_annual_ratio_q"])

    def test_published_schema_and_ratio_serialization(self):
        with TemporaryDirectory() as output:
            target = Path(output) / "run"
            self.assertEqual(main(ROOT, target), 0)
            with (target / "panel.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames)[:8], PANEL_COLUMNS)
                panel = list(reader)
            self.assertEqual(len(panel), 9)
            self.assertEqual(len(panel[0]["mean_bp"].split(".")[1]), 15)
            self.assertEqual(str(F(panel[0]["full_annual_ratio_q"])), panel[0]["full_annual_ratio_q"])
            with (target / "sign_changes.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(tuple(csv.DictReader(file).fieldnames), FLIP_COLUMNS)

    def test_failed_manifest_preserves_stop_and_nine_keys(self):
        with TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root, out = tmp / "inputs", tmp / "run"
            for rel in {*PATHS, MANIFEST}:
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / rel, dest)
            with (root / MONTHS).open("a", encoding="utf-8") as stream:
                stream.write("\n")
            self.assertEqual(main(root, out), 2)
            result = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(result["issue"]["reason"], "SHA256_MISMATCH")
            with (out / "panel.csv").open(newline="", encoding="utf-8") as file:
                panel = list(csv.DictReader(file))
            self.assertEqual(len(panel), 9)
            self.assertTrue(all(row["status"] == "STOP" and row["mean_bp"] == "" for row in panel))
