import copy
import gzip
import json
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from analysis import common_exits, refusal_histories
from positions import EvidenceError, history, price_at, read_path
from run import EXITS, INPUTS, JOURNALS, MANIFEST, SESSIONS, build, load_bytes, match_manifest, measure, paths_from_sources, rows


ROOT = ROLE.parents[4]


class ReadingTests(unittest.TestCase):
    def test_only_the_nine_year_files_are_read(self):
        used = []
        original = Path.read_bytes

        def guarded(path):
            used.append(path.relative_to(ROOT))
            self.assertNotIn("_prefix_", path.name)
            return original(path)

        with patch.object(Path, "read_bytes", guarded):
            values, hashes, issues = load_bytes(ROOT)
            match_manifest(values, hashes)
        self.assertEqual(set(used), set(INPUTS))
        self.assertEqual(sum(name.suffix == ".gz" for name in used), 9)
        self.assertEqual(issues, [])

    def test_changed_manifest_stops_before_decompression(self):
        values, hashes, _ = load_bytes(ROOT)
        data = json.loads(values[MANIFEST])
        first = next(iter(JOURNALS.values()))
        data[first.name] = "0" * 64
        values[MANIFEST] = json.dumps(data).encode()
        with self.assertRaisesRegex(EvidenceError, first.name):
            match_manifest(values, hashes)

    def test_missing_and_modified_source_files(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.assertEqual(build(root)["summary.json"]["status"], "UNKNOWN")
            changed = root / SESSIONS
            changed.parent.mkdir(parents=True)
            changed.write_bytes(b"signal,date\n")
            result = build(root)["summary.json"]
            self.assertEqual(result["status"], "STOP")
            self.assertTrue(any(item["key"] == SESSIONS.as_posix() and item["status"] == "STOP" for item in result["issues"]))


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.values, _, issues = load_bytes(ROOT)
        if issues:
            raise AssertionError(issues)
        cls.paths, cls.path_rows = paths_from_sources(cls.values)
        cls.summary, cls.histories, cls.comparison = measure(cls.values)

    def test_observed_year_boundaries_and_budget(self):
        self.assertEqual(len(self.paths), 9)
        self.assertEqual(sum(path.transitions for path in self.paths.values()), 1518)
        self.assertEqual({key for key, path in self.paths.items() if path.terminal is not None}, {("2", "H"), ("2", "B")})
        m = self.paths["2", "M"]
        self.assertEqual((m.last, m.last_nav, m.terminal, m.reason), ("2020-04-01", 113_929_208_999, None, "REQUIRED_EXIT"))
        self.assertEqual(self.summary["budget"], {"commands": 97, "unused": 29, "new_commands": 0})

    def test_common_signals_and_exit_key_classes(self):
        common = self.summary["common_by_regime"]
        self.assertEqual([row["same_active_signals"] for row in common], [9, 8, 4])
        self.assertEqual([row["common_signals"] for row in common], [9, 8, 4])
        self.assertEqual([row["last_common"] for row in common], ["2020-09-01", "2020-08-03", "2020-04-01"])
        self.assertEqual([row["keys"] for row in common], [34, 31, 20])
        self.assertEqual([row["filled_orders"] for row in common], [72, 63, 44])
        self.assertEqual([row["refused_orders"] for row in common], [5, 7, 1])
        self.assertEqual(sum(len(item["models"]) for item in self.comparison["common_mandatory_keys"]), 192)
        self.assertEqual(self.summary["refused_keys_by_models"], {"HBM": 2, "HM": 3, "M": 1})

    def test_all_thirteen_histories_keep_actual_quantities(self):
        self.assertEqual(len(self.histories), 13)
        totals = Counter()
        for item in self.histories:
            r, model, sid = (item[key] for key in ("regime", "model", "security_id"))
            totals[r, model] += 1
            final = item["signal_history"][-1]
            first = item["filled_changes"][0]
            self.assertEqual(first["date"], item["opening_dates"][0])
            self.assertEqual(first["held_before"], 0)
            self.assertGreater(first["filled"], 0)
            self.assertEqual(sum(row["filled"] for row in item["filled_changes"]), final["before"]["shares"])
            self.assertEqual(final["before"]["shares"], final["after"]["shares"])
            self.assertEqual(final["ordered_change"], -final["before"]["shares"])
            self.assertEqual((final["quote_active_flag"], final["target_shares"], final["target_rule"]), ("0", 0, "CELL"))
            self.assertEqual((final["filled"], final["fee_micro"], final["issue_turnover_micro"]), (0, 0, 0))
            self.assertEqual(final["date"], self.paths[r, model].last)
            self.assertTrue(sid.startswith("CUSIP."))
        self.assertEqual(dict(totals), {("0", "H"): 2, ("0", "B"): 1, ("0", "M"): 2,
                                        ("1", "H"): 3, ("1", "B"): 1, ("1", "M"): 3, ("2", "M"): 1})

    def test_april_m_opened_two_against_target_four_and_kept_two(self):
        case = self.summary["april"]
        m = case["books"]["M"]
        h = next(item for item in self.histories if item["regime"] == "2")
        first = h["filled_changes"][0]
        self.assertEqual((case["security_id"], case["signal"], case["date"]),
                         ("CUSIP.29364G103", "2020-03-31", "2020-04-01"))
        self.assertEqual((first["date"], first["target_shares"], first["ordered_change"], first["filled"], first["price_cents"]),
                         ("2020-03-02", 4, 2, 2, 13_919))
        self.assertEqual((m["before"]["shares"], m["after"]["shares"], m["row_status"]), (2, 2, "REFUSED"))
        self.assertEqual((case["mark_cents"], case["limit_cents"], case["execution_cents"]), (13_035, 12_384, 12_379))
        self.assertEqual(m["issue_turnover_to_signal_micro"], 278_380_000)
        self.assertEqual(Fraction(m["before"]["weight_bp"]), Fraction(260_700_000 * 10_000, 112_623_345_383))
        self.assertEqual(Fraction(m["after"]["weight_bp"]), Fraction(247_580_000 * 10_000, 113_929_208_999))

    def test_april_h_b_absence_is_not_a_zero_target_or_refusal(self):
        case = self.summary["april"]["books"]
        for model, before, day, filled in (("H", 210_195_570_000, 70_733_920_000, 9),
                                            ("B", 233_408_420_000, 80_040_730_000, 6)):
            row = case[model]
            self.assertEqual((row["before"]["shares"], row["after"]["shares"], row["row_status"]), (0, 0, "NO_ORDER"))
            self.assertEqual((row["book_turnover_before_day_micro"], row["book_turnover_day_micro"]), (before, day))
            self.assertEqual(row["required_filled_in_window"], filled)
            self.assertIsNone(row["quote_active_flag"])
            self.assertIsNone(row["target_shares"])
            self.assertIsNone(row["filled"])
            self.assertFalse(row["active_set_member"])

    def test_active_sale_has_saved_numeric_target_and_no_exit_flag(self):
        case = next(item for item in self.histories if item["regime"] == "0" and item["model"] == "B")
        sale = next(row for row in case["filled_changes"] if row["date"] == "2020-06-01")
        self.assertEqual((sale["held_before"], sale["filled"], sale["target_shares"], sale["held_after"]), (134, -103, 31, 31))
        self.assertTrue(sale["active_set_member"])
        self.assertFalse(sale["required_exit"])

    def test_missing_exits_and_unverified_dates_do_not_gain_evidence(self):
        _, detail = common_exits(self.paths)
        with self.assertRaisesRegex(EvidenceError, "Таблица отказов"):
            refusal_histories(self.paths, rows(self.values[EXITS])[:-1], detail)
        case = self.summary["april"]
        with self.assertRaisesRegex(EvidenceError, "Непроверенная дата"):
            history(self.paths["2", "M"], case["security_id"], "2020-04-02")

    def test_changed_movement_breaks_own_position_reconciliation(self):
        key = ("2", "M")
        log = json.loads(gzip.decompress(self.values[JOURNALS[key]]))
        bad = copy.deepcopy(log)
        release = next(row for row in bad["observations"] if row["date"] == "2020-03-02")
        market = release["record"]["payload"]["market"]["fills"]
        target = self.summary["april"]["security_id"]
        next(f for f in market if f["security_id"] == target)["filled"] = 1
        calendar = [(row["signal"], row["date"]) for row in rows(self.values[SESSIONS])]
        with self.assertRaisesRegex(EvidenceError, target):
            read_path(*key, bad, self.path_rows[key], calendar)

    def test_regular_close_cannot_replace_the_execution_quote(self):
        w = self.paths["2", "M"].windows["2020-04-01"]
        code = self.summary["april"]["security_id"]
        without_execution = [row for row in w.execution_prices if row.get("phase") != "execution"]
        self.assertEqual(price_at(without_execution, "close", code, w.date), 12_379)
        with self.assertRaisesRegex(EvidenceError, "execution"):
            price_at(without_execution, "execution", code, w.date)

    def test_yearly_risk_remains_unknown_after_observed_stop(self):
        for model, mass in (("H", "5/9"), ("B", "5/9"), ("M", "1")):
            risk = self.summary["annual_risk"][model]
            self.assertEqual((risk["missing_mass"], risk["verdict"], risk["var95_micro"], risk["es95_micro"]),
                             (mass, "UNKNOWN", None, None))
        stopped = [row for row in self.summary["paths"] if row["continuation"] == "STOP"]
        self.assertEqual(len(stopped), 7)
        self.assertTrue(all(row["terminal_micro"] is None and row["last_nav_micro"] > 0 for row in stopped))

    def test_reproducible_outputs_with_limits_and_statuses(self):
        output = build(ROOT)
        self.assertEqual(set(output), {"summary.json", "comparison.json", "histories.json", "section.md"})
        self.assertEqual(output["summary.json"]["status"], "OK")
        self.assertIn("Годовой риск остается UNKNOWN", output["section.md"])
        self.assertIn("23,15 / 21,73", output["section.md"])


if __name__ == "__main__":
    unittest.main()
