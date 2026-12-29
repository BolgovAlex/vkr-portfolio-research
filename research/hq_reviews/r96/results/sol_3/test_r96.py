"""Авторские проверки покрытия, денежных форм и воспроизводимости"""

import csv
import json
import re
import shutil
import unittest
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import calculations as calc
from evidence import ALLOWED, BASE, MANIFEST, SOURCES, Evidence, EvidenceIssue
from run import CLAIM_FIELDS, analyze, main


ROOT = Path(__file__).resolve().parents[5]


class Diagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = Evidence(ROOT)
        cls.results, issues = analyze(ROOT)
        if issues:
            raise AssertionError(issues)

    def test_pinned_paths_and_amount_of_inputs(self):
        self.assertEqual(len(ALLOWED), 25)
        self.assertEqual(self.evidence.hashes.keys(), ALLOWED)
        self.assertEqual(self.evidence.issues, {})

    def test_exclusion_uses_two_calendars_and_the_full_event_keys(self):
        first, second, total = self.results["coverage"]
        self.assertEqual((first["price_gaps"], second["price_gaps"]), (79, 345))
        self.assertEqual((first["remaining"], second["remaining"]), (10, 10))
        self.assertEqual((total["price_gaps"], total["excluded"], total["remaining"]), (424, 404, 20))
        self.assertEqual((total["signal_gaps"], total["close_gaps"]), (16, 408))
        self.assertEqual((total["kept"], total["new"], total["exit"]), (13, 4, 3))
        self.assertEqual(total["positions_unknown"], total["dated_rights_overlap"])
        self.assertEqual((total["event_conditions_missing"], total["events_excluded"]), (40, 20))

    def test_cta_and_rates_are_intersected_once_per_key(self):
        c, = self.results["right_price_overlap"]
        self.assertEqual((c["cta_matched"], c["cta_stop"]), (7, 13))
        self.assertEqual((c["conditional_rate"], c["rate_carried_outside"], c["rate_added"]), (17, 4, 13))
        self.assertEqual((c["both"], c["only_rate"], c["only_cta"], c["neither"]), (7, 10, 0, 3))
        self.assertEqual((c["unscaled_match"], c["scaled_match"], c["cta_scaled_conflicts"]), (19, 4, 7))
        self.assertEqual((c["next_signal_zero"], c["next_signal_known"], c["no_later_signal_in_window"]),
                         (12, 12, 5))

    def test_open_symbols_keep_candidates_separate_from_unknowns(self):
        by = {v["symbol"]: v for v in self.results["open_events"]}
        self.assertEqual({k: (r["date"], r["r88_basis"], r["candidate_close_usd"]) for k, r in by.items()}, {
            "MRK": ("2021-03-12", "NO_USD_ROW", D("74.60")),
            "T": ("2021-04-08", "NO_USD_ROW", D("30")),
            "O": ("2021-04-30", "ABSENT", D("69.15")),
        })
        self.assertEqual(by["O"]["other_phase_usd"], by["O"]["candidate_close_usd"])
        for r in by.values():
            self.assertEqual((r["nominal_usd_per_share"], r["official_close_usd"],
                              r["paid_close"], r["available_at"]), ("UNKNOWN",) * 4)

    def test_masking_and_cta_are_separate_samples(self):
        broad = [r for r in self.results["masked_errors"] if r["sample"] == "MASK_FOUR"]
        narrow = [r for r in self.results["masked_errors"] if r["sample"] == "MASK_EVENT"]
        cta = self.results["cta_errors"]
        self.assertEqual(len(broad), 4)
        self.assertEqual({(r["n"], r["dates"]) for r in broad}, {(14214, 408)})
        self.assertEqual({(r["n"], r["dates"]) for r in narrow}, {(246, 171)})
        self.assertEqual({(r["n"], r["dates"], r["issues"]) for r in cta}, {(7, 7, 3)})
        self.assertTrue(all(r["after_bp"] < r["before_bp"] for r in narrow))
        self.assertEqual(cta[0]["method"], "PREV")
        self.assertGreater(cta[0]["after_bp"], cta[0]["before_bp"])
        self.assertLess(cta[1]["after_bp"], cta[1]["before_bp"])

    def test_nee_stock_mark_and_right_with_both_units(self):
        r, = self.results["nee_arithmetic"]
        self.assertEqual((r["previous_close_usd"], r["event_close_usd"]), (D("198.94"), D("198.21")))
        self.assertEqual(r["stock_change_usd"], (r["event_close_usd"] - r["previous_close_usd"]) * r["shares"])
        self.assertEqual((r["break_even_rate_usd"], r["stock_change_usd"], r["right_usd"]),
                         (D("0.73"), D(-73), D(125)))
        self.assertEqual((r["value_change_usd"], r["secondary_value_change_usd"]), (D(52), D("-41.75")))
        self.assertEqual(r["actually_available_usd"], "UNKNOWN")

    def test_timeline_does_not_count_redemption_as_second_receipt(self):
        timeline = {r["phase"]: r for r in self.results["nee_timeline"]}
        self.assertEqual(timeline["RIGHT_AT_CLOSE"]["date"], "2019-05-31")
        self.assertEqual(timeline["RIGHT_AT_CLOSE"]["right_usd"], 125)
        self.assertEqual(timeline["RIGHT_AT_CLOSE"]["available_from_event_usd"], 0)
        self.assertEqual(timeline["PLANNED_PAYMENT_CLOSE"]["date"], "2019-06-17")
        self.assertEqual(timeline["PLANNED_PAYMENT_CLOSE"]["payment_this_phase_usd"], 125)
        self.assertEqual(timeline["PLANNED_PAYMENT_CLOSE"]["right_usd"], 0)
        self.assertEqual(timeline["PLANNED_PAYMENT_CLOSE"]["available_from_event_usd"], 0)
        self.assertEqual(timeline["MODEL_OPEN"]["date"], "2019-06-18")
        self.assertEqual(timeline["MODEL_OPEN"]["payment_this_phase_usd"], 0)
        self.assertEqual(timeline["MODEL_OPEN"]["available_from_event_usd"], 125)
        self.assertEqual(timeline["BROKER_RECORD"]["status"], "UNKNOWN")

    def test_archive_telescopes_with_exact_ratios_and_separate_window(self):
        a, = self.results["archive_example"]
        self.assertEqual((a["start"], a["end"]), ("2020-07-31", "2020-08-31"))
        self.assertLess(a["full_month_q"], 1)
        self.assertGreater(a["no_rights_month_q"], 1)
        self.assertEqual(a["month_shift_q"], a["start_effect_q"] * a["end_effect_q"])
        self.assertEqual(a["year_shift_q"], a["no_rights_year_q"] / a["full_year_q"])
        self.assertEqual(f"{a['month_shift_bp']:.6f}", "6.580739")
        self.assertEqual(f"{a['year_shift_sum_bp']:.6f}", "-0.065597")
        self.assertGreater(a["full_year_mean_bp"], 0)
        self.assertGreater(a["no_rights_year_mean_bp"], 0)

    def test_duplicate_event_key_is_stopped(self):
        evidence = Evidence(ROOT)
        path = SOURCES["cases"]
        original = evidence.buffers[path]
        evidence.buffers[path] = original + original.splitlines()[1] + b"\n"
        with self.assertRaises(EvidenceIssue) as error:
            calc.open_events(evidence)
        self.assertEqual(error.exception.item["status"], "STOP")

    def test_missing_cta_check_keeps_masking_and_other_sections(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            clone_inputs(root)
            (root / SOURCES["chapter88"]).unlink()
            results, issues = analyze(root)
            self.assertEqual(issues["cta_errors"]["status"], "UNKNOWN")
            self.assertIn("masked_errors", results)
            self.assertIn("nee_arithmetic", results)
            self.assertIn("archive_example", results)
            out = root / "out"
            self.assertEqual(main(root, out), 0)
            self.assertEqual(json.loads((out / "summary.json").read_text())["status"], "PARTIAL")

    def test_bad_hash_stops_affected_analyses_without_new_substitution(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            clone_inputs(root)
            with (root / SOURCES["priority"]).open("a", encoding="utf-8") as file:
                file.write("\n")
            out = root / "out"
            self.assertEqual(main(root, out), 2)
            result = json.loads((out / "summary.json").read_text())
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(result["issues"]["nee_arithmetic"]["status"], "STOP")
            self.assertIsNone(result["findings"]["nee"])
            self.assertEqual(result["findings"]["coverage"]["remaining"], 20)
            self.assertTrue((out / "claims.csv").is_file())
            self.assertFalse((out / "timeline.svg").exists())

    def test_outputs_repeat_and_claims_point_to_exact_cells(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            first, second = root / "a", root / "b"
            self.assertEqual(main(ROOT, first), 0)
            self.assertEqual(main(ROOT, second), 0)
            self.assertEqual({p.name for p in first.iterdir()}, {p.name for p in second.iterdir()})
            for file in first.iterdir():
                self.assertEqual(file.read_bytes(), (second / file.name).read_bytes())
            with (first / "claims.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames), CLAIM_FIELDS)
                claims = list(reader)
            self.assertEqual(len(claims), len({r["id"] for r in claims}))
            self.assertEqual(len(claims), len({(r["metric"], r["period"]) for r in claims}))
            self.assertTrue(all(r["id"].startswith("sol_3_") for r in claims))
            for r in claims:
                self.assertIn(r["scope"], ("DATA", "ARCHIVE"))
                if r["value"] != "UNKNOWN":
                    self.assertRegex(r["value"], r"^-?\d+(\.\d+)?$")
                path = first / Path(r["source_path"]).name
                conditions, field = r["source_key"].rsplit("/", 1)
                conditions = dict(pair.split("=", 1) for pair in conditions.split(","))
                with path.open(newline="", encoding="utf-8") as file:
                    found = [row for row in csv.DictReader(file)
                             if all(row[k] == v for k, v in conditions.items())]
                self.assertEqual(len(found), 1, r)
                self.assertEqual(found[0][field], r["value"], r)
            summary = json.loads((first / "summary.json").read_text())
            self.assertEqual((summary["role"], summary["status"], summary["base_commit"]), ("sol_3", "OK", BASE))
            self.assertEqual(summary["scope_status"]["market_replay"], "STOP")
            self.assertEqual(summary["scope_status"]["actual_cash_available"], "UNKNOWN")
            document = (first / "manuscript.md").read_text()
            self.assertNotRegex(document, r"\bR(?:85|86|87|88|95|96)\b")
            svg = ElementTree.parse(first / "timeline.svg")
            self.assertIn("2019-06-18", "".join(svg.getroot().itertext()))
            for name in ("manuscript.md", "defense.md"):
                for link in re.findall(r"\[[^]]+\]\(([^)]+)\)", (first / name).read_text()):
                    self.assertTrue((first / link).is_file(), link)


def clone_inputs(root):
    for rel in ALLOWED | {MANIFEST}:
        output = root / rel
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, output)
