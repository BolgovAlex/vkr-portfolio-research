import csv
from fractions import Fraction
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from calculations import archive_scale, mechanism, yearly
from deliverables import CLAIMS, plain, study, summary, tables
from run import run
from sources import ARCHIVE_YEARS, CASES, FEE, KEY_FIELDS, PAIR, ROLE_DIR, ROUND, SECURITY, Store, SYNTH_YEARS, EvidenceError, source_path
from text import defense, manuscript


ROOT = Path(__file__).resolve().parents[5]
F = Fraction


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = study(Store(ROOT))

    def test_exact_weight_cell_all_modes_and_book_years(self):
        for year in SYNTH_YEARS:
            rows = self.data.opening[year].data
            self.assertEqual(len(rows), 8)
            for model, target in (("H", 922), ("M", 589)):
                own = [row for row in rows if row["model"] == model]
                self.assertEqual(tuple(row["case"] for row in own), CASES)
                for row in own:
                    quantity = row["weight_q"] * row["start_usd"] / row["signal_price_usd"]
                    self.assertEqual(quantity, row["continuous_shares_q"])
                    self.assertTrue(target <= quantity < target + 1)
                    self.assertEqual((row["target_shares"], row["submitted_shares"], row["filled_shares"]),
                                     (target, target, target))
                    self.assertEqual(row["capital_q"], 1 - FEE * row["weight_q"])

    def test_h_at_cap_m_internal_with_same_printed_moments(self):
        rows = self.data.opening["2019"].data
        h, m = rows[0], rows[4]
        self.assertEqual(h["weight_q"], F(10000, 100003))
        self.assertEqual(h["weight_q"], h["capital_q"] / 10)
        self.assertGreater(h["kelly_slope"], 0)
        self.assertLess(h["max_inactive"], 0)
        self.assertLess(m["max_inactive"], 0)
        self.assertTrue(0 < m["weight_q"] < m["capital_q"] / 10)
        self.assertEqual((h["mean_bp"], h["variance"]), (m["mean_bp"], m["variance"]))

    def test_second_target_equal_but_orders_reflect_own_holdings(self):
        for year in SYNTH_YEARS:
            rows = self.data.opening[year].data
            self.assertEqual({row["next_target_shares"] for row in rows}, {0})
            self.assertEqual({(row["model"], row["next_held_shares"], row["next_submitted_shares"], row["next_filled_shares"])
                              for row in rows}, {("H", 922, -922, -922), ("M", 589, -589, -589)})
            self.assertEqual({row["next_date"] for row in rows}, {f"{year}-02-01"})

    def test_first_close_gap_from_value_cash_and_fees(self):
        for year in SYNTH_YEARS:
            row = self.data.mechanism[year].data
            self.assertEqual(row["qty_gap"], 333)
            self.assertEqual(row["first_stock_diff_usd"], 333 * F("10.83"))
            self.assertEqual(row["first_cash_diff_usd"], F("-3607.471917"))
            self.assertEqual(row["first_cash_diff_usd"] + row["first_stock_diff_usd"], F("-1.081917"))
            self.assertEqual(row["first_nav_diff_usd"], -333 * F("10.83") * FEE)

    def test_same_quantity_has_opposite_signed_gap_after_accrual(self):
        for year, mark, expected in (("2019", "10.89", "102.148083"), ("2021", "10.87", "95.488083")):
            row = self.data.mechanism[year].data
            rights_gap = F("0.25") * row["qty_gap"]
            revaluation = (F(mark) - F("10.83")) * row["qty_gap"]
            self.assertEqual((row["earned_h_usd"], row["earned_m_usd"]), (F("230.50"), F("147.25")))
            self.assertEqual(row["earned_diff_usd"], rights_gap)
            self.assertEqual(row["accrual_price_move_diff_usd"], revaluation)
            self.assertEqual(row["accrual_nav_diff_usd"], revaluation + rights_gap + row["first_nav_diff_usd"])
            self.assertEqual(row["accrual_nav_diff_usd"], F(expected))
            self.assertTrue(row["first_nav_diff_usd"] < 0 < row["accrual_nav_diff_usd"])

    def test_rights_payment_and_availability_are_separate(self):
        for year, open_day in (("2019", "2019-02-04"), ("2021", "2021-02-02")):
            row = self.data.mechanism[year].data
            self.assertEqual(row["pay_close"], f"{year}-02-01")
            self.assertEqual(row["available_open"], open_day)
            self.assertEqual(row["pay_day_earned_diff_usd"], 0)
            self.assertEqual(row["paid_diff_usd"], F("83.25"))

    def test_year_end_reconciles_exactly_and_keeps_composition_distinct(self):
        for year, nav, price, rights_days in (("2019", "108.717093", "23.53", 62), ("2021", "102.011088", "17.06", 60)):
            row = self.data.year[year].data
            self.assertEqual((row["closings"], row["quantity_days"], row["composition_days"]), (252, 252, 0))
            self.assertEqual((row["later_target_days"], row["later_order_days"], row["rights_days"]), (11, 11, rights_days))
            self.assertEqual(row["price_move_diff_usd"], F(price))
            self.assertEqual(row["nav_diff_usd"], F(nav))
            self.assertEqual(row["nav_diff_usd"], row["price_move_diff_usd"] + row["earned_diff_usd"] + row["negative_fee_diff_usd"])
            self.assertEqual(row["earned_diff_usd"], row["paid_diff_usd"] + row["open_diff_usd"])
            self.assertEqual(row["residual_usd"], 0)

    def test_archive_scale_years_and_both_archived_interval_endpoints(self):
        expected = ("2.419672812542", "1.797865321080", "3.927670347710")
        for year, mean in zip(ARCHIVE_YEARS, expected, strict=True):
            row = self.data.archive[year].data
            self.assertEqual(row["mean_bp_per_month"], F(mean))
            self.assertTrue(0 < row["mean_bp_per_month"] < row["threshold_bp_per_month"])
            self.assertTrue(row["exact_block_low_bp"] < 0 < row["exact_block_high_bp"])
            self.assertEqual(row["block_months"], 6)
            self.assertEqual(row["accepted_status"], "UNCERTAIN")

    def test_mutated_right_stops_its_own_arithmetic(self):
        store = Store(ROOT)
        key = ("2021", PAIR, SECURITY, "2021-01-29", "dividends")
        table = store.table("claim_pairs")
        original = table[key]
        table[key] = original | {"right_earned_micro": "0"}
        with self.assertRaises(EvidenceError) as caught:
            mechanism(store, "2021")
        self.assertEqual(caught.exception.issue.status, "STOP")
        self.assertEqual(mechanism(store, "2019")["earned_diff_usd"], F("83.25"))
        self.assertEqual(yearly(store, "2021")["nav_diff_usd"], F("102.011088"))

    def test_swapped_period_identity_stops_narrative(self):
        store = Store(ROOT)
        table = store.table("intervals")
        key = ("2020", PAIR, "6")
        table[key] = table[key] | {"mean_bp": "0"}
        with self.assertRaises(EvidenceError) as caught:
            archive_scale(store, "2020")
        self.assertEqual(caught.exception.issue.status, "STOP")
        self.assertIsNotNone(archive_scale(store, "2019"))

    def test_data_outside_the_role_is_rejected_before_reading(self):
        store = Store(ROOT)
        with self.assertRaises(EvidenceError) as caught:
            store.raw("unlisted")
        self.assertEqual(caught.exception.issue.status, "STOP")
        self.assertNotIn(source_path("unlisted").as_posix(), store.seen)

    def test_manuscript_numerical_example_and_relative_defense_links(self):
        body = manuscript(self.data)
        self.assertTrue(body.startswith("### Почему один прогноз"))
        self.assertIn(r"\frac{100\,000}{10{,}84}", body)
        self.assertNotIn(r"100\{,}000", body)
        self.assertIn(r"333(10{,}89-10{,}83)+333\times0{,}25-1{,}081917=102{,}148083", body)
        self.assertNotRegex(body, r"\bR9[356]\b")
        links = [line for line in defense(self.data).splitlines() if "](" in line]
        self.assertEqual(len(links), 5)
        self.assertTrue(all(re.fullmatch(r"\[[^]]+\]\([a-z_]+\.csv\)", line) for line in links))

    def test_all_claims_trace_back_to_their_fields(self):
        data = {name: (columns, list(rows)) for name, columns, rows in tables(self.data)}
        columns, claims = data["claims"]
        self.assertEqual(columns, CLAIMS)
        identifiers = [line["id"] for line in claims]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertTrue(all(i.startswith("sol_1-") for i in identifiers))
        self.assertEqual({row["scope"] for row in claims}, {"SYNTHETIC", "ARCHIVE"})
        for line in claims:
            src = Path(line["source_path"])
            self.assertEqual(src.parent, ROLE_DIR / "output")
            selectors = dict(token.split("=", 1) for token in line["source_key"].split("|"))
            field = selectors.pop("field")
            _, rows = data[src.stem]
            row, = [r for r in rows if all(str(r[k]) == v for k, v in selectors.items())]
            self.assertEqual(line["value"], plain(row[field]))
            self.assertRegex(line["value"], r"^-?\d+(?:\.\d+)?$")
            self.assertTrue(line["period"] and line["limit"] and line["unit"])

    def test_summary_does_not_pool_archive_years_with_teaching_calendars(self):
        result = summary(self.data)
        self.assertEqual((result["role"], result["status"]), ("sol_1", "OK"))
        self.assertEqual(result["findings"]["synthetic_quantity_day_count"], 504)
        self.assertEqual(len(result["findings"]["synthetic"]), 2)
        self.assertEqual(len(result["findings"]["archive"]), 3)
        self.assertEqual(result["findings"]["role_market_conclusion"], "UNKNOWN")

    def test_runner_preserves_independent_results_for_missing_and_corrupt_sources(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            files = [ROUND / "sol_1.sha256", *(source_path(name) for name in (*KEY_FIELDS, "synth_text", "archive_text")
                                               if name != "first")]
            for rel in files:
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / rel).read_bytes())
            output = root / "partial"
            self.assertEqual(run(root, output), 0)
            data = json.loads((output / "summary.json").read_bytes())
            self.assertEqual(data["status"], "PARTIAL")
            self.assertEqual(data["findings"]["synthetic_quantity_day_count"], 504)
            self.assertEqual(len(data["findings"]["archive"]), 3)
            with (output / "claims.csv").open(newline="", encoding="utf-8") as file:
                claims = list(csv.DictReader(file))
            self.assertTrue(any(row["value"] == "UNKNOWN" and row["id"].endswith("target_shares") for row in claims))
            self.assertTrue(any(row["id"] == "sol_1-2019-nav_diff_usd-synthetic"
                                and row["value"] == "108.717093" for row in claims))
            (root / source_path("trace")).write_bytes(b"corrupted")
            output = root / "stop"
            self.assertEqual(run(root, output), 1)
            data = json.loads((output / "summary.json").read_bytes())
            self.assertEqual(data["status"], "STOP")
            self.assertEqual(data["findings"]["synthetic_quantity_day_count"], "UNKNOWN")
            self.assertEqual(len(data["findings"]["archive"]), 3)


if __name__ == "__main__":
    unittest.main()
