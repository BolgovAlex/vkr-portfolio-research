import csv
import shutil
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import report
import run


ROOT = Path(__file__).resolve().parents[5]
OBS = ROOT / run.R66 / "observations"
FORECAST = ROOT / run.FORECAST / "forecasts.csv"
MATRICES = ROOT / run.FORECAST / "matrices"


class ExactScoring(unittest.TestCase):
    def test_decimals_have_no_binary_conversion(self):
        self.assertEqual(adapter.exact("0.10000000000000001", "rate"), Fraction(10_000_000_000_000_001, 10**17))
        with self.assertRaises(adapter.EvidenceError):
            adapter.exact("NaN", "scenario")

    def test_spread_ordered_identity_and_zero_on_degenerate_score(self):
        different = adapter.Distribution.from_values((Fraction(1), Fraction(-1)))
        self.assertEqual((different.distance(0), different.half_spread, different.score(0)),
                         (1, Fraction(1, 2), Fraction(1, 2)))
        equal = adapter.Distribution.from_values((Fraction(0),) * 3)
        self.assertEqual(equal.score(0), 0)
        self.assertEqual(equal.score(2), 2)

    def test_joint_rows_keep_negative_dependence(self):
        a = [-1, 1] + [0] * 14
        b = [1, -1] + [0] * 14
        ids = [f"TEST.{i:02}" for i in range(adapter.WIDTH)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "joint.csv"
            with path.open("w", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(ids)
                writer.writerows((a, b) * (adapter.SCENARIOS // 2))
            law = adapter.read_matrix(path, ids)
        self.assertEqual(law.values, (0,) * adapter.SCENARIOS)
        self.assertEqual(adapter.basket([-1, -1] + [0] * 14), Fraction(-1, 10))
        self.assertEqual(adapter.basket([1] * 16), Fraction(4, 5))

    def test_rank_reports_ties_separately(self):
        law = adapter.Distribution.from_values((Fraction(-1), Fraction(0), Fraction(0), Fraction(1)))
        self.assertEqual(law.rank(Fraction(0)), (1, 2, 1))

    def test_extrema_with_two_knots_and_right_tail(self):
        h = adapter.Distribution.from_values((Fraction(0),))
        b = adapter.Distribution.from_values((Fraction(1),))
        broad = adapter.extrema(h, b, Fraction(-1))
        tight = adapter.extrema(h, b, Fraction(1, 2))
        self.assertEqual((broad["lo"], broad["hi"], broad["arghi"], broad["arglo"]), (-1, 1, -1, 1))
        self.assertEqual((tight["lo"], tight["hi"], tight["tail_from_z"]), (-1, 0, 1))
        self.assertEqual(adapter.delta_at(h, b, Fraction(1_000)), -1)
        final = adapter.extrema(h, b, Fraction(2))
        self.assertEqual((final["lo"], final["hi"], final["nodes"]), (-1, -1, 1))

    def test_outcome_uses_post_entry_gross_rights(self):
        row = {"signal": "2020-01-31", "security_id": "TEST", "status": "CONDITIONAL",
               "entry_usd": "4.00", "exit_usd": "5.00"}
        self.assertEqual(adapter.realized(row, Fraction(1, 4)), Fraction(5, 16))
        self.assertIsNone(adapter.realized({**row, "status": "UNKNOWN"}, Fraction(1, 4)))


class PublishedStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = adapter.analyze(OBS, FORECAST, MATRICES)
        cls.rows = {r["signal"]: r for r in cls.data["rows"]}
        cls.results = report.summarize(cls.data["rows"], cls.data["bounds"])

    def test_fixed_coverage_and_no_december_score(self):
        self.assertEqual(self.data["status"], "OK")
        self.assertEqual(run.verify_coverage(self.data), {"CONDITIONAL": 9, "UNKNOWN": 2, "INCOMPLETE": 1})
        a = self.rows["2020-11-30"]
        self.assertEqual((a["observed"], a["exit"], a["z"], a["lo_bp"]), (0, "UNKNOWN", "UNKNOWN", "UNKNOWN"))
        self.assertNotIn("2020-11-30", {s["signal"] for s in self.data["scenarios"]})

    def test_all_training_windows_precede_signals(self):
        path = ROOT / run.FORECAST / "intervals.csv"
        self.assertEqual(run.validate_intervals(path, self.data["last_train_exit"]), 720)

    def test_rights_on_entry_excluded_exit_included(self):
        panel = adapter.indexed(OBS / "panel.csv", ("signal", "security_id"))
        events = adapter.indexed(OBS / "events.csv", ("signal", "security_id", "date"))
        gaps = adapter.indexed(OBS / "gaps.csv", ("signal", "security_id", "date", "kind"))
        rights, _, _ = adapter.validate_actions(panel, events, gaps)
        a, b = ("2019-12-31", "CUSIP.871829107"), ("2020-06-30", "CUSIP.205887102")
        self.assertEqual(events[(*a, "2020-01-02")]["rate_usd"], "0.45")
        self.assertEqual(rights[a], 0)
        self.assertEqual(events[(*b, "2020-08-03")]["boundary"], "EXIT")
        self.assertEqual(rights[b], Fraction(17, 80))

    def test_components_and_sign_match_complete_cases(self):
        a = self.results["complete"]
        self.assertEqual((a["b_lower"], a["h_lower"], a["ties"]), (5, 4, 0))
        self.assertEqual(report.bpf(a["delta_bp"]), "−39,75")
        self.assertEqual(a["delta_bp"], a["delta_distance_bp"] + a["delta_spread_credit_bp"])
        self.assertEqual(a["delta_bp"], a["b_bp"] - a["h_bp"])
        for r in self.data["rows"]:
            if r["status"] == "CONDITIONAL":
                self.assertEqual(r["lo_bp"], r["hi_bp"])
                self.assertEqual(r["lo_bp"], r["delta_bp"])
                self.assertEqual(r["b_below"] + r["b_equal"] + r["b_above"], adapter.SCENARIOS)

    def test_nearer_mean_but_higher_loss(self):
        a = self.rows["2020-01-31"]
        self.assertLess(abs(a["b_mean_error_bp"]), abs(a["h_mean_error_bp"]))
        self.assertEqual((a["h_below"], a["b_below"]), (10, 6))
        self.assertLess(a["delta_distance_bp"], 0)
        self.assertLess(a["b_half_spread_bp"], a["h_half_spread_bp"])
        self.assertEqual(report.bpf(a["delta_bp"]), "+9,60")
        self.assertEqual(self.results["examples"][0]["signal"], a["signal"])

    def test_two_missing_share_one_z_each_with_attainable_tight_endpoints(self):
        by_key = {(r["signal"], r["domain"], r["side"]): r for r in self.data["bounds"]}
        for key, row in by_key.items():
            self.assertEqual(row["z_witness"], adapter.WEIGHT * (row["observed_y_sum"] + row["missing_y_witness"]))
            self.assertEqual(row["delta_bp"], row["b_bp"] - row["h_bp"])
            self.assertGreaterEqual(row["z_witness"], row["z_min"])
            if key[1] == "tight":
                self.assertGreaterEqual(row["missing_y_witness"], -1)
        june = by_key["2020-05-29", "tight", "lo"]
        self.assertEqual(june["missing_y_witness"], -1)
        self.assertLess(by_key["2020-05-29", "conservative", "lo"]["missing_y_witness"], -1)
        self.assertEqual(len([s for s in self.data["details"] if s["status"] == "UNKNOWN"]), 2)
        self.assertTrue(all(x["source_events"][0]["status"] == "STOP" for x in self.data["details"]))

    def test_full_horizon_bounds_use_11_equal_weights_and_preserve_sign(self):
        wide, tight = self.results["aggregate_bounds"]
        self.assertEqual((wide["weight_per_date"], tight["weight_per_date"]), ("1/11", "1/11"))
        self.assertEqual((report.bpf(wide["lo_bp"]), report.bpf(tight["lo_bp"]), report.bpf(tight["hi_bp"])),
                         ("−40,86", "−39,88", "−18,52"))
        self.assertLess(wide["lo_bp"], tight["lo_bp"])
        self.assertEqual(wide["hi_bp"], tight["hi_bp"])
        self.assertEqual((wide["sign"], tight["sign"]), ("NEGATIVE", "NEGATIVE"))

    def test_leaving_out_one_date_can_reverse_comparison(self):
        reversed = [r for r in self.results["omitted"] if r["changes_sign"]]
        self.assertEqual(len(self.results["omitted"]), 9)
        self.assertEqual([(r["omitted_signal"], r["sign"], report.bpf(r["delta_bp"])) for r in reversed],
                         [("2020-03-31", 1, "+0,04")])

    def test_readable_thesis_and_figure_have_units(self):
        text = report.chapter(self.data["rows"], self.results, self.data["bounds"])
        svg = report.figure(self.data["rows"])
        self.assertEqual(ElementTree.fromstring(svg).attrib["role"], "img")
        self.assertIn("CRPS B−H, б.п.", svg)
        for found in ("−39,75", "+0,04", "−39,88", "−18,52", "−100,00%", "+181,18%", "figure.svg"):
            self.assertIn(found, text)


class RejectTampering(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    @staticmethod
    def modify(path, change):
        with path.open(newline="") as file:
            reader = csv.DictReader(file)
            fields = reader.fieldnames
            rows = list(reader)
        change(rows)
        with path.open("w", newline="") as file:
            writer = csv.DictWriter(file, fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_header_swap_stops_before_scoring(self):
        filename = "2019-12-31_history_separate.csv"
        path = self.temp / filename
        rows = (MATRICES / filename).read_text().splitlines()
        ids = rows[0].split(",")
        ids[0], ids[1] = ids[1], ids[0]
        path.write_text(",".join(ids) + "\n" + "\n".join(rows[1:]) + "\n")
        result = adapter.analyze(OBS, FORECAST, self.temp)
        self.assertEqual((result["status"], result["rows"]), ("STOP", []))
        self.assertEqual(result["issues"][0]["key"], filename)

    def test_junction_must_have_one_price(self):
        folder = self.temp / "observations"
        shutil.copytree(OBS, folder)
        def edit(rows):
            next(r for r in rows if (r["signal"], r["security_id"]) ==
                 ("2020-01-31", "CUSIP.018802108"))["entry_usd"] = "59.53"
        self.modify(folder / "panel.csv", edit)
        result = adapter.analyze(folder, FORECAST, MATRICES)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], "panel.csv/2020-01-31/CUSIP.018802108/junction")

    def test_inserting_entry_right_into_y_stops(self):
        folder = self.temp / "observations"
        shutil.copytree(OBS, folder)
        def edit(rows):
            next(r for r in rows if (r["signal"], r["security_id"]) ==
                 ("2019-12-31", "CUSIP.871829107"))["known_rights_usd"] = "0.45"
        self.modify(folder / "panel.csv", edit)
        result = adapter.analyze(folder, FORECAST, MATRICES)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], "panel.csv/2019-12-31/CUSIP.871829107")

    def test_training_exit_at_signal_stops(self):
        target = self.temp / "forecasts.csv"
        shutil.copyfile(FORECAST, target)
        def edit(rows):
            rows[0]["last_train_exit"] = rows[0]["signal"]
        self.modify(target, edit)
        result = adapter.analyze(OBS, target, MATRICES)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/last_train_exit"))

    def test_input_hash_rejects_missing_and_changed_bytes(self):
        pinned, issue = run.verify_inputs(ROOT)
        self.assertIsNone(issue)
        key = next(iter(pinned))
        self.assertEqual(run.verify_inputs(self.temp)[1]["key"], key)
        candidate = self.temp / key
        candidate.parent.mkdir(parents=True)
        candidate.write_text("changed")
        self.assertEqual(run.verify_inputs(self.temp)[1]["reason"], "Не совпадает SHA-256")


if __name__ == "__main__":
    unittest.main()
