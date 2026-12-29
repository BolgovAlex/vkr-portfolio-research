"""Авторские проверки уровней, архивной формулы и ссылок утверждений"""

import csv
import json
import unittest
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import archive
import synthetic
from evidence import EvidenceIssue, FEE, claim_number, records
from run import claims, collect, run, summarize
from synthetic import Level, Ticket, compare

ROOT = Path(__file__).resolve().parents[5]


class UnitTest(unittest.TestCase):
    def make_ticket(self, case="WALK", side="BUY"):
        sign = 1 if side == "BUY" else -1
        return Ticket(case, "B", "ZZ.001", side, 3, 3, F(1000), F(1000 + 2 * sign),
                      F(1000 + 3 * sign), F(1000 + 10 * sign),
                      (Level(1, 2 * sign, 1000 + 3 * sign), Level(2, sign, 1000 + 7 * sign)))

    def test_signed_price_and_separate_commission(self):
        for side, gross in (("BUY", F("30.13")), ("SELL", F("29.87"))):
            with self.subTest(side=side):
                t = self.make_ticket(side=side)
                part = t.prefix(3)
                self.assertEqual(part.gross, gross)
                self.assertEqual(part.vwap, gross * 100 / 3)
                self.assertEqual((part.movement, part.spread, part.depth), (F(".06"), F(".03"), F(".04")))
                self.assertEqual(part.fee, FEE * gross)
                self.assertEqual(part.all_in, F(".13") + FEE * gross)

    def test_prefix_stops_inside_recorded_level(self):
        t = replace(self.make_ticket(), requested=6, filled=6,
                    levels=(Level(1, 2, 1003), Level(2, 4, 1007)))
        part = t.prefix(4)
        self.assertEqual(part.levels, ((1, 2, 1003), (2, 2, 1007)))
        self.assertEqual(part.gross, F("40.20"))
        self.assertEqual(part.vwap, F(1005))
        with self.assertRaisesRegex(EvidenceIssue, "выходит за"):
            t.prefix(7)

    def test_zero_quantity_has_no_price(self):
        t = replace(self.make_ticket(), case="THIN", filled=0, levels=(Level(1, 0, 1003), Level(2, 0, 1007)))
        pair = compare(self.make_ticket(), t)
        self.assertIsNone(pair.equal_thin.vwap)
        self.assertEqual(pair.equal_thin.fee, 0)
        self.assertEqual(pair.matched_delta, 0)
        self.assertEqual(pair.volume_delta, -pair.full_walk.all_in)

    def test_comparison_rejects_changed_reference_or_ladder(self):
        walk = self.make_ticket()
        thin = self.make_ticket("THIN")
        with self.assertRaisesRegex(EvidenceIssue, "ориентир"):
            compare(walk, replace(thin, mark=F(1001)))
        with self.assertRaisesRegex(EvidenceIssue, "цены уровней"):
            compare(walk, replace(thin, levels=(Level(1, 2, 1003), Level(2, 1, 1008))))


class PinnedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = collect(ROOT)
        cls.claims = claims(cls.tables)

    def test_reconciled_orders_and_books(self):
        pairs = self.tables["tickets"]
        self.assertEqual(len(pairs), 41)
        self.assertEqual({row["status"] for row in pairs}, {"OK"})
        self.assertEqual([(r["model"], r["orders"], r["walk_filled"], r["matched_qty"]) for r in self.tables["walk_thin"]],
                         [("H", 13, 1080, 397), ("B", 14, 1209, 388), ("M", 14, 1076, 408)])
        for row in self.tables["walk_thin"]:
            self.assertEqual(row["status"], "OK")
            matched, volume, total = (F(row[k]) for k in ("matched_all_in_delta_usd_exact", "volume_effect_usd_exact", "full_delta_usd_exact"))
            self.assertGreater(matched, 0)
            self.assertLess(total, 0)
            self.assertEqual(matched + volume, total)
            self.assertEqual(matched, F(row["matched_depth_delta_usd_exact"]) + F(row["matched_fee_delta_usd_exact"]))
        b = self.tables["walk_thin"][1]
        self.assertEqual(F(b["full_delta_usd_exact"]), F("-56.723917"))
        self.assertEqual(F(b["matched_all_in_delta_usd_exact"]), F("9.251551"))
        self.assertEqual(F(b["volume_effect_usd_exact"]), F("-65.975468"))

    def test_buy_sell_vwap_and_order_inversion_in_cents(self):
        study = {(r["side"], r["sample"]): r for r in self.tables["execution_example"]}
        buy, sell = (study[side, "WALK_FULL"] for side in ("BUY", "SELL"))
        self.assertEqual(F(buy["vwap_usd_exact"]), F(100157, 3700))
        self.assertEqual(F(sell["vwap_usd_exact"]), F("134.43"))
        self.assertLess(F(buy["adverse_cents_exact"]), F(sell["adverse_cents_exact"]))
        self.assertGreater(F(buy["adverse_bp_exact"]), F(sell["adverse_bp_exact"]))
        for row in study.values():
            self.assertEqual(F(row["adverse_bp_exact"]), 100 * F(row["adverse_pct_exact"]))
            self.assertEqual(F(row["fee_usd_exact"]), FEE * F(row["gross_usd_exact"]))
        self.assertEqual([study["BUY", key]["quantity"] for key in ("WALK_MATCHED", "THIN_MATCHED")], [99, 99])
        self.assertEqual([study["SELL", key]["quantity"] for key in ("WALK_MATCHED", "THIN_MATCHED")], [6, 6])

    def test_archive_coverage_and_fixed_cost_gap(self):
        coverage = self.tables["archive_coverage"][0]
        self.assertEqual((coverage["submitted"], coverage["recorded"], coverage["missing"]), (1412, 1387, 25))
        self.assertEqual(coverage["reason_of_missing_execution"], "UNKNOWN")
        annual = self.tables["archive_comparison"][0]
        self.assertEqual((annual["b_missing"], annual["m_missing"]), (8, 8))
        self.assertEqual(F(annual["gap_at_3_usd_exact"]) - F(annual["gap_at_10_usd_exact"]), F("176.819356"))
        self.assertEqual(F(annual["gap_at_10_usd_exact"]), F("3369.345920"))

    def test_archive_reserve_prior_basis_and_first_signal(self):
        old, high = self.tables["reserve_example"]
        self.assertEqual(old["arithmetic_result"], "COVERED")
        self.assertEqual(high["arithmetic_result"], "DEFICIT")
        self.assertEqual((high["signal"], high["execution"]), ("2020-10-30", "2020-11-02"))
        self.assertEqual(F(old["margin_usd_exact"]), F("415.796648"))
        self.assertEqual(F(high["margin_usd_exact"]), F("-121.752840"))
        self.assertEqual(F(high["signal_extra_fee_usd_exact"]), F("500.752511"))
        self.assertEqual(F(high["reserve_extra_over_3_usd_exact"]), F("36.796977"))
        self.assertEqual(F(high["margin_reduction_per_bp_usd_exact"]), F("76.792784"))
        self.assertEqual(F(old["margin_usd_exact"]) - F(high["margin_usd_exact"]), F("537.549488"))
        self.assertEqual(high["spendability"], "UNKNOWN")

    def test_missing_level_preserves_other_ticket_and_archive(self):
        def read(root, path):
            rows = records(root, path)
            if path == synthetic.LEVELS:
                return [r for r in rows if (r["case"], r["model"], r["security_id"], r["level"])
                        != ("THIN", "B", "CUSIP.65473P105", "2")]
            return rows

        with patch("synthetic.records", side_effect=read):
            outcome = collect(ROOT)
        self.assertEqual([r["status"] for r in outcome["walk_thin"]], ["OK", "UNKNOWN", "OK"])
        self.assertEqual([r["status"] for r in outcome["execution_example"]], ["UNKNOWN"] * 3 + ["OK"] * 3)
        self.assertEqual(outcome["archive_comparison"][0]["status"], "OK")
        self.assertEqual(summarize(ROOT, outcome, claims(outcome))["status"], "PARTIAL")

    def test_missing_aggregate_control_preserves_execution_examples(self):
        def read(root, path):
            if path == synthetic.RECEIPTS:
                raise EvidenceIssue("UNKNOWN", "Нет контрольной сводки")
            return records(root, path)

        with patch("synthetic.records", side_effect=read):
            outcome = collect(ROOT)
        self.assertEqual({row["status"] for row in outcome["walk_thin"]}, {"UNKNOWN"})
        self.assertEqual({row["status"] for row in outcome["execution_example"]}, {"OK"})

    def test_inconsistent_prior_amount_stops_reserve_only(self):
        def read(root, path):
            rows = records(root, path)
            if path == archive.PACKETS:
                for row in rows:
                    if (row["year"], row["model"], row["month"], row["rate_bp"]) == ("2020", "B", "11", "10"):
                        row["prior_gross_usd_exact"] = str(F(row["prior_gross_usd_exact"]) + 1)
            return rows

        with patch("archive.records", side_effect=read):
            outcome = collect(ROOT)
        self.assertEqual(outcome["reserve_example"][1]["status"], "STOP")
        self.assertEqual(outcome["archive_comparison"][0]["status"], "OK")
        self.assertEqual(outcome["walk_thin"][1]["status"], "OK")

    def test_missing_annual_source_preserves_reserve(self):
        def read(root, path):
            if path == archive.ANNUAL:
                raise EvidenceIssue("UNKNOWN", "Нет годовой сводки")
            return records(root, path)

        with patch("archive.records", side_effect=read):
            outcome = collect(ROOT)
        self.assertEqual(outcome["archive_coverage"][0]["status"], "UNKNOWN")
        self.assertEqual(outcome["archive_comparison"][0]["status"], "UNKNOWN")
        self.assertTrue(all(r["status"] == "OK" for r in outcome["reserve_example"]))

    def test_every_claim_points_to_a_single_derived_field(self):
        self.assertEqual(len(set(row["id"] for row in self.claims)), len(self.claims))
        self.assertEqual({row["scope"] for row in self.claims}, {"SYNTHETIC", "ARCHIVE"})
        for row in self.claims:
            self.assertTrue(row["id"].startswith("sol_4_"))
            key, field = row["source_key"].split(";field=")
            items = dict(x.split("=", 1) for x in key.split(","))
            table = self.tables[Path(row["source_path"]).stem]
            matches = [r for r in table if all(str(r.get(k, "")) == v for k, v in items.items())]
            self.assertEqual(len(matches), 1)
            self.assertEqual(row["value"], claim_number(matches[0].get(field)))

    def test_command_writes_contract_and_defense_links(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            run(ROOT, out)
            summary = json.loads((out / "summary.json").read_text())
            self.assertEqual(summary["status"], "OK")
            self.assertEqual(summary["role"], "sol_4")
            self.assertEqual(sum(p.is_file() for p in out.iterdir()), 11)
            with (out / "claims.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, ["id", "scope", "period", "metric", "value", "unit",
                                                     "source_path", "source_key", "limit"])
                self.assertEqual(len(list(reader)), summary["counts"]["claims"])
            links = [line for line in (out / "defense.md").read_text().splitlines() if line.startswith("[")]
            self.assertTrue(links)
            for link in links:
                target = link.split("](", 1)[1][:-1]
                self.assertTrue((out / target).is_file())


if __name__ == "__main__":
    unittest.main()
