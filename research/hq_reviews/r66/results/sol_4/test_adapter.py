import csv
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from adapter import analyze
from timing import coordinates


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
HQ = REPO / "research/hq_reviews"
OBSERVATIONS = HQ / "r66/observations"
FORECASTS = HQ / "r25/results/astra/forecasts.csv"


def modify_csv(source, destination, change):
    with source.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        rows = [change(row) for row in reader]
        fields = reader.fieldnames or []
    with destination.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class TimingTest(unittest.TestCase):
    def test_exact_entry_and_exit_average_both_orders(self):
        record = {"signal_cents": 10_000, "entry_usd": Fraction(80), "end_usd": Fraction(120), "exit_usd": Fraction(90),
                  "status": "CONDITIONAL", "missing": frozenset()}
        result = coordinates(record)
        self.assertEqual((result["calendar"], result["aligned"]), (Fraction(1, 5), Fraction(1, 8)))
        self.assertEqual((result["entry_first_bp"], result["entry_second_bp"]), (3000, 2250))
        self.assertEqual((result["exit_first_bp"], result["exit_second_bp"]), (-3000, -3750))
        self.assertEqual((result["entry_bp"], result["exit_bp"], result["total_shift_bp"]), (2625, -3375, -750))
        self.assertEqual(result["interaction_bp"], -750)

    def test_known_signal_and_end_do_not_infer_missing_basis_or_exit(self):
        record = {"signal_cents": 10_000, "entry_usd": Fraction(101), "end_usd": Fraction(102), "exit_usd": Fraction(103),
                  "status": "UNKNOWN", "missing": {"BASIS"}}
        result = coordinates(record)
        self.assertIsNone(result["aligned"])
        self.assertIsNone(result["calendar"])
        self.assertIsNone(result["entry_bp"])
        result = coordinates({**record, "status": "INCOMPLETE", "missing": frozenset(), "exit_usd": None})
        self.assertIsNone(result["calendar"])
        self.assertIsNone(result["total_shift_bp"])


class PublishedPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = analyze(OBSERVATIONS, FORECASTS, Path("/nonexistent/matrices-not-used"))

    def test_primary_table_preserves_unknown_rights_and_omits_incomplete_window(self):
        result = self.result
        self.assertEqual((result["status"], result["issues"], len(result["rows"])), ("OK", [], 176))
        self.assertEqual(result["summary"]["coverage"], {
            "keys": 192, "price_pairs": 176, "gross_conditional": 174, "gross_unknown": 2, "incomplete": 16,
        })
        self.assertEqual(result["summary"]["same_issue_price_stitches"], 124)
        self.assertFalse(any(row["signal"] == "2020-11-30" for row in result["rows"]))
        unavailable = [row for row in result["rows"] if row["source_status"] == "UNKNOWN"]
        self.assertEqual({row["security_id"] for row in unavailable}, {"CUSIP.58933Y105", "CUSIP.00206R102"})
        self.assertTrue(all(row["status"] == "CONDITIONAL" and row["scope"] == "PRICE_ONLY" for row in unavailable))
        for row in result["rows"]:
            self.assertEqual(Fraction(row["entry_bp"]) + Fraction(row["exit_bp"]),
                             10_000 * (Fraction(row["aligned"]) - Fraction(row["calendar"])))
        json.dumps(result, allow_nan=False)

    def test_alternative_dates_and_gross_entry_stress_are_distinct(self):
        price = self.result["summary"]["price_losses"]["overall"]
        self.assertEqual((price["key_strict_flips"], price["date_strict_flips"]), (20, 3))
        self.assertAlmostEqual(float(Fraction(price["aligned_loss_bp"])), -5.506879, places=6)
        self.assertAlmostEqual(float(Fraction(price["calendar_loss_bp"])), -6.906603, places=6)
        stress = self.result["summary"]["entry_stress"]
        changed = {signal for signal, row in stress["by_signal"].items() if row["strict_status"] == "CROSS"}
        self.assertEqual(changed, {"2020-01-31", "2020-04-30", "2020-07-31"})
        average = stress["equal_date_mean"]
        self.assertEqual((average["n_known"], average["n_dates"], average["interior_knots"]), (174, 11, 30))
        self.assertEqual((average["zero_status"], average["strict_status"]), ("NO", "NO"))
        self.assertLess(Fraction(average["max_delta_bp"]), 0)

    def test_price_version_conflict_stops_at_exact_stitch(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            for name in ("events.csv", "gaps.csv"):
                copyfile(OBSERVATIONS / name, folder / name)

            def change(row):
                if (row["signal"], row["security_id"]) == ("2019-12-31", "CUSIP.018802108"):
                    return {**row, "exit_usd": "59.53"}
                return row

            modify_csv(OBSERVATIONS / "panel.csv", folder / "panel.csv", change)
            result = analyze(folder, FORECASTS, None)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"], [{"key": "panel.csv/2019-12-31/CUSIP.018802108/2020-02-03",
                                              "reason": "STITCH_PRICE_VERSION_CONFLICT"}])

    def test_direct_import_and_future_training_are_checked(self):
        spec = spec_from_file_location("hq_r66_sol_4", HERE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("missing role adapter")
        imported = module_from_spec(spec)
        spec.loader.exec_module(imported)
        with TemporaryDirectory() as work:
            forecast = Path(work) / "forecasts.csv"

            def change(row):
                if (row["signal"], row["security_id"], row["method"]) == ("2019-12-31", "CUSIP.018802108", "history"):
                    return {**row, "last_train_exit": "2019-12-31"}
                return row

            modify_csv(FORECASTS, forecast, change)
            result = imported.analyze(OBSERVATIONS, forecast, None)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"], [{"key": "forecasts.csv/2019-12-31/CUSIP.018802108/history/last_train_exit",
                                              "reason": "TRAINING_REACHES_SIGNAL"}])


if __name__ == "__main__":
    unittest.main()
