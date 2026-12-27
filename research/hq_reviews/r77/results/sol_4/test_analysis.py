import json
import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from evidence import MANIFEST, PATH_FILES, PATH_KEYS, indexed_phase, input_bytes, projection, submitted_row
from run import analyze, generate, market_key, ratio_bp, unique_blocks


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r77").is_dir())


class SavedEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables = analyze(REPO)
        cls.unique = cls.tables["blocked_market_keys.csv"]
        cls.blocked = cls.tables["blocked_orders.csv"]
        cls.counts = {(row["scope"], row["category"]): (row["policy_rows"], row["market_keys"])
                      for row in cls.tables["order_counts.csv"]}

    def test_scoped_journal_and_unknown_year_risk(self):
        loaded, hashes = input_bytes(REPO)
        self.assertEqual(len([name for name in loaded if name.endswith(".json.gz")]), 9)
        self.assertEqual(set(name for name in loaded if name.endswith(".json.gz")), set(PATH_FILES.values()))
        self.assertIn(MANIFEST, hashes)
        self.assertEqual((self.summary["saved_commands"], self.summary["complete_paths"], self.summary["stopped_paths"]),
                         (97, 2, 7))
        self.assertEqual(self.summary["annual_risk"], "UNKNOWN")
        self.assertEqual(self.summary["new_attempt"], "STOP")
        for model, risk in self.summary["risk_from_saved_record"].items():
            self.assertEqual(risk["missing_mass"], "1" if model == "M" else "5/9")
            self.assertIsNone(risk["var95_micro"])
            self.assertIsNone(risk["es95_micro"])

    def test_cost_and_order_denominators_are_separate(self):
        expected = {("all", "submitted"): (957, 503), ("all", "filled"): (913, 484),
                    ("all", "rejected"): (44, 25), ("all", "required_refused"): (13, 6),
                    ("all", "ordinary_refused"): (31, 19), ("all", "required_filled"): (213, 103),
                    ("stopped", "required_filled"): (151, 76), ("complete", "required_filled"): (62, 43)}
        for key, counts in expected.items():
            self.assertEqual(self.counts[key], counts)
        self.assertGreater(self.counts["all", "filled"][1] + self.counts["all", "rejected"][1],
                           self.counts["all", "submitted"][1])
        self.assertTrue(all("gross_micro" not in row for row in self.tables["order_counts.csv"]))
        self.assertEqual({(row["regime"], row["model"]) for row in self.tables["cost_by_path_side.csv"]}, set(PATH_KEYS))
        self.assertEqual(len(self.tables["cost_by_path_side.csv"]), 18)
        for row in self.tables["cost_by_path_side.csv"]:
            self.assertEqual(row["fee_bp_of_turnover"], "3")
            self.assertEqual(row["cost_micro"], row["fee_micro"] + row["drift_micro"])
            self.assertEqual(row["fills"], row["adverse"] + row["favourable"] + row["at_mark"])
        full_buy = next(row for row in self.tables["cost_by_path_side.csv"]
                        if (row["regime"], row["model"], row["side"]) == ("2", "H", "buy"))
        self.assertEqual((full_buy["drift_micro"], full_buy["fee_micro"], full_buy["cost_bp_of_start"]),
                         (897_770_000, 110_918_943, "1008688943/10000000"))
        self.assertIsNone(ratio_bp(0, 0))

    def test_published_refusals_are_not_executions_or_duplicated_prices(self):
        self.assertEqual((len(self.blocked), len(self.unique)), (13, 6))
        self.assertEqual(sum(row["policy_rows"] for row in self.unique), len(self.blocked))
        self.assertEqual(len({market_key(row) for row in self.unique}), len(self.unique))
        self.assertTrue(all(row["gross_micro"] == row["fee_micro"] == 0 for row in self.blocked))
        self.assertTrue(all("shares" not in row for row in self.unique))
        issue = next(row for row in self.unique if row["security_id"] == "CUSIP.110122108")
        self.assertEqual((issue["models"], issue["policy_rows"], issue["ticks_below_limit"]), ("H B M", 3, 42))

    def test_every_saved_price_has_an_exact_identity_and_limit_check(self):
        for row in self.blocked:
            with self.subTest(key=market_key(row)):
                base = Fraction(row["nominal_close_cents"], row["nominal_mark_cents"])
                unrounded = base * Fraction(row["execution_scale"]) / Fraction(row["signal_scale"])
                stored = Fraction(row["close_cents"], row["mark_cents"])
                threshold = Fraction(row["limit_cents"], row["mark_cents"])
                pieces = (base - 1, unrounded - base, stored - unrounded)
                columns = ("nominal_move_bp", "mode_move_bp", "rounding_bp")
                self.assertEqual(tuple(Fraction(row[name]) for name in columns), tuple(10_000 * part for part in pieces))
                self.assertEqual(sum(pieces) * 10_000, Fraction(row["conditional_move_bp"]))
                self.assertLess(unrounded, threshold)
                self.assertEqual(10_000 * (threshold - stored), Fraction(row["limit_gap_bp"]))
        split = self.summary["blocked_prices"]
        self.assertEqual((split["nominal_below_relative_limit_keys"], split["only_after_scale_below_relative_limit_keys"],
                          split["rounding_changed_limit_side_keys"]), (1, 5, 0))
        self.assertEqual((split["min_gap_bp"], split["max_gap_bp"], split["min_gap_ticks"], split["max_gap_ticks"]),
                         ("10000/2607", "25625/66", 2, 328))

    def test_rendered_figure_and_outputs(self):
        with TemporaryDirectory() as target:
            generate(REPO, Path(target))
            output = Path(target)
            figure = ElementTree.parse(output / "price_attribution.svg")
            text = " ".join(figure.getroot().itertext())
            self.assertIn("CUSIP.205887102", text)
            self.assertIn("CUSIP.29364G103", text)
            self.assertIn("цензурирован", text)
            self.assertEqual(json.loads((output / "summary.json").read_text(encoding="utf-8")), self.summary)


class EvidenceBoundaryTests(unittest.TestCase):
    def test_unavailable_price_is_not_taken_from_close_or_other_policy(self):
        issue = "SYNTHETIC_01"
        priced = {"phase": "close", "security_id": issue, "cents": 99, "nominal_cents": 99, "scale": "1",
                  "source_sha256": "0" * 64}
        unavailable = dict(priced, phase="execution", status="UNKNOWN")
        record = {"prices": {"records": [priced, unavailable, {"diagnostic": "unrelated"}]}}
        self.assertIsNone(projection(indexed_phase(record, "execution")[(issue,)], 99, issue))
        self.assertEqual(projection(indexed_phase(record, "close")[(issue,)], 99, issue), (99, "1", "0" * 64))
        with self.assertRaises(ValueError):
            projection(priced, 100, issue)
        _, tables = analyze(REPO)
        by_key = [row for row in tables["blocked_orders.csv"] if row["security_id"] == "CUSIP.110122108"]
        by_key[1] = dict(by_key[1], price_attribution_status="UNKNOWN", nominal_move_bp=None)
        grouped = unique_blocks(by_key)
        self.assertEqual(grouped[0]["price_attribution_status"], "UNKNOWN")
        self.assertIsNone(grouped[0]["nominal_move_bp"])
        self.assertEqual(grouped[0]["policy_rows"], 3)

    def test_saved_refusal_cannot_be_substituted_for_satisfied_limit(self):
        obs = {"signal": "2020-03-31", "date": "2020-04-01"}
        order = {"security_id": "SYNTHETIC_01", "change": -2, "held": 2, "required_exit": True, "limit_cents": 90}
        refused = {"change": -2, "filled": 0, "price_cents": 89, "fee_micro": 0, "required_exit": True, "release": None}
        self.assertEqual(submitted_row("2", "M", obs, order, refused, 100)["gross_micro"], 0)
        with self.assertRaises(ValueError):
            submitted_row("2", "M", obs, order, dict(refused, price_cents=90), 100)
        with self.assertRaises(ValueError):
            submitted_row("2", "M", obs, order, dict(refused, fee_micro=1), 100)

    def test_input_hash_first(self):
        with TemporaryDirectory() as target:
            manifest = Path(target) / MANIFEST
            manifest.parent.mkdir(parents=True)
            manifest.write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Изменилась опись"):
                input_bytes(Path(target))


if __name__ == "__main__":
    unittest.main()
