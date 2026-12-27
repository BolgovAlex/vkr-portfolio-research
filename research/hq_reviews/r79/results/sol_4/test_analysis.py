import json
import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from evidence import MODELS, unique_anchor_candidates
from run import analyze, calculate_slice, dot, generate
from section import render


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r79").is_dir())


def dense(items, width):
    row = [Fraction(0)] * width
    for col, value in items:
        row[col] = Fraction(value)
    return row


class LedgerEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables, cls.witnesses = analyze(REPO)
        cls.by_system = {(row["year"], row["date"], row["variant"]): row for row in cls.tables["systems.csv"]}
        cls.proofs = {(row["year"], row["date"], row["variant"]): row for row in cls.witnesses}

    def test_exact_cardinalities_and_no_year_carry(self):
        scope = self.summary["systems_by_year"]
        self.assertEqual([scope[year]["sums"]["sessions"] for year in ("2019", "2020", "2021")], [253, 254, 253])
        self.assertEqual(len(self.by_system), 1520)
        self.assertEqual(len(self.proofs), 1520)
        self.assertEqual(len(self.tables["held_marks.csv"]), 10494)
        self.assertGreater(self.by_system["2019", "2019-12-31", "sums"]["columns"], 0)
        self.assertEqual(self.by_system["2020", "2019-12-31", "sums"]["columns"], 0)
        self.assertEqual(self.by_system["2020", "2019-12-31", "with_execution"]["rank"], 0)
        self.assertEqual(scope["all"]["sums"]["rank_counts"], {0: 3, 3: 757})

    def test_anchors_and_positive_values_are_conditional(self):
        scope = self.summary["systems_by_year"]["all"]
        self.assertEqual(scope["sums"]["conditional_coordinates"], 0)
        self.assertEqual(scope["with_execution"]["conditional_coordinates"], 499)
        self.assertEqual(scope["with_execution"]["unknown_coordinates"], 9995)
        self.assertEqual((scope["used_anchors"], scope["extra_determined_without_direct_anchor"]), (480, 19))
        self.assertEqual(scope["with_execution"]["full_rank_occupied_sessions"], 36)
        self.assertEqual((self.summary["archive_fills"], self.summary["execution_price_keys"],
                          self.summary["conflicting_execution_price_keys"], self.summary["unique_anchors_outside_system"]),
                         (1387, 646, 0, 166))
        self.assertEqual(len(self.tables["missing_execution.csv"]), 25)
        self.assertTrue(all(row["market_price_status"] == "UNKNOWN" for row in self.tables["held_marks.csv"]))
        for row in self.by_system.values():
            self.assertEqual((row["status"], row["max_abs_equation_residual_usd"], row["nonpositive_coordinates"]),
                             ("OK", 0, 0))

    def test_active_marks_are_missing_even_when_there_are_open_positions(self):
        actual = self.summary["systems_by_year"]["all"]["active_coverage"]
        self.assertEqual((actual["OUTSIDE_SYSTEM"], actual["UNKNOWN_IN_SYSTEM"], actual["ONLY_WITH_EXECUTION_HYPOTHESIS"]),
                         (265, 311, 0))
        self.assertEqual(len(self.tables["signal_coverage.csv"]), 576)
        is_signal = [row for row in self.by_system.values() if row["is_signal"]]
        self.assertEqual(len(is_signal), 72)
        self.assertTrue(all(row["anchors"] == 0 for row in is_signal))

    def test_saved_witnesses_are_exact_and_use_local_indices(self):
        for year, day, variant, issue in [("2019", "2019-02-01", "with_execution", "CUSIP.29364G103"),
                                           ("2020", "2020-01-31", "sums", "CUSIP.25746U109")]:
            rows = [row for row in self.tables["held_marks.csv"] if (row["year"], row["date"]) == (year, day)]
            system = self.by_system[year, day, variant]
            certificate = self.proofs[year, day, variant]
            anchor_order = certificate["anchor_columns"]
            picked = next(row for row in rows if row["security_id"] == issue)
            col = picked["column"]
            matrix = [[row[f"post_{model}"] for row in rows] for model in MODELS]
            rhs = [system[f"marked_{model}_usd"] for model in MODELS]
            for i in anchor_order:
                matrix.append([int(j == i) for j in range(len(rows))])
                rhs.append(rows[i]["anchor_model_price_usd"])
            if picked[f"{variant}_witness_kind"] == "null_basis":
                direction = dense(certificate["null_basis"][picked[f"{variant}_witness_index"]], len(rows))
                self.assertNotEqual(direction[col], 0)
                self.assertTrue(all(dot(direction, row) == 0 for row in matrix))
            else:
                self.assertEqual(picked[f"{variant}_witness_kind"], "row_combination")
                entry = next(row for row in certificate["row_combinations"] if row["column"] == col)
                weights = dense(entry["row_weights"], len(matrix))
                self.assertEqual([dot(weights, column) for column in zip(*matrix, strict=True)],
                                 [int(j == col) for j in range(len(rows))])
                self.assertEqual(dot(weights, rhs), Fraction("88.83"))

    def test_examples_are_driven_by_archive_values(self):
        chapter = render(self.summary)
        for label in ("10 494", "499", "19", "265", "311", "88,83", "105\\cdot8t-120\\cdot7t=0"):
            self.assertIn(label, chapter)
        self.assertEqual(self.summary["examples"]["signal_null_direction"]["equation_changes_usd"], [0, 0, 0])


class InputAndProofBoundaryTests(unittest.TestCase):
    def test_conflicting_model_prices_do_not_fix_a_coordinate(self):
        key = ("2021", "2021-01-04", "SYNTHETIC_01")
        agreed, conflicts = unique_anchor_candidates({key: [{"model_price_usd": Fraction(100)},
                                                             {"model_price_usd": Fraction(101)}]})
        self.assertEqual(agreed, {})
        self.assertEqual(conflicts[key], [100, 101])

    def test_augmented_contradiction_retains_base_and_nonpositive_is_not_price(self):
        own = {"SYNTHETIC_01": (1, 1, 1)}
        systems, held, coverage, certs = calculate_slice("2021", "2021-01-04", own, [Fraction(0)] * 3,
                                                            [(1, "SYNTHETIC_01"), (2, "SYNTHETIC_02")],
                                                            {"SYNTHETIC_01": Fraction(3)})
        self.assertEqual((systems[0]["status"], systems[1]["status"]), ("OK", "STOP"))
        self.assertEqual((held[0]["sums_status"], held[0]["sums_fixed_value_usd"]), ("NONPOSITIVE", 0))
        self.assertEqual(coverage[1]["coverage"], "OUTSIDE_SYSTEM")
        self.assertEqual(coverage[1]["price_status"], "UNKNOWN")
        contradiction = certs[1]["contradiction"]
        self.assertIsNotNone(contradiction)
        assert contradiction is not None
        self.assertNotEqual(Fraction(contradiction["residual_usd"]), 0)

    def test_missing_manifest_stops_before_emitting_results(self):
        with TemporaryDirectory() as repo, TemporaryDirectory() as out:
            with self.assertRaisesRegex(ValueError, "ledger.sha256"):
                generate(Path(repo), Path(out))
            result = json.loads((Path(out) / "summary.json").read_bytes())
            self.assertEqual((result["input_status"], result["dependent_mark_coverage"]), ("STOP", "UNKNOWN"))
            self.assertEqual(len(list(Path(out).iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
