import csv
from fractions import Fraction as F
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import Observation, analyze, level_losses, row_metrics
from summary import aggregate, coverage_counts, missing_range


ROOT = HERE.parents[4]
H = ("-0.2", "0", "0.2")
B = ("-0.15", "0.05", "0.15")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def find(rows, **key):
    return next(row for row in rows if all(row[field] == value for field, value in key.items()))


def artificial():
    panel, forecasts = [], []
    windows = (("2020-01-31", "2020-02-03", "2020-02-28", "2020-03-02", "100", "109", "1"),
               ("2020-02-28", "2020-03-02", "2020-03-31", "2020-04-01", "109", "119.9", "0"),
               ("2020-03-31", "2020-04-01", "2020-04-30", "UNKNOWN", "119.9", "UNKNOWN", "2"))
    for index, (signal, entry, end, exit_day, start, finish, rights) in enumerate(windows):
        for rank, sid in enumerate(("X", "Y"), 1):
            status = "INCOMPLETE" if index == 2 else "UNKNOWN" if index == 1 and sid == "Y" else "CONDITIONAL"
            panel.append(dict(signal=signal, security_id=sid, ordinal=rank, entry=entry, exit=exit_day, end=end,
                              entry_usd=start, exit_usd=finish, known_rights_usd=rights,
                              missing="PRICE|CASH" if status == "UNKNOWN" else "NONE", status=status))
            quantiles = (B, H) if index == 1 else (H, B)
            for method, (lo, med, hi) in zip(("history", "boosted_market"), quantiles, strict=True):
                forecasts.append(dict(signal=signal, security_id=sid, method=method, ordinal=rank,
                                      q05=lo, q50=med, q95=hi, last_train_exit="2019-12-02", status="PASS"))
    return panel, forecasts


class InputAndScoringTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.panel, self.forecasts = artificial()

    def run_sample(self):
        write_csv(self.root / "panel.csv", self.panel)
        write_csv(self.root / "forecasts.csv", self.forecasts)
        return analyze(self.root, self.root / "forecasts.csv", self.root / "no-matrices")

    def test_exact_pinball_and_rights_at_paired_horizon(self):
        answer = self.run_sample()
        self.assertEqual(answer["status"], "OK")
        row = find(answer["rows"], signal="2020-01-31", security_id="X")
        self.assertEqual(row["y"], "1/10")
        self.assertEqual([F(row[field]) for field in ("d05_bp", "d50_bp", "d95_bp")], [-25, -250, -25])
        self.assertEqual((F(row["h_bp"]), F(row["b_bp"]), F(row["delta_bp"])), (F(700, 3), F(400, 3), -100))
        self.assertEqual(json.loads(json.dumps(answer)), answer)

    def test_primary_equal_date_differs_from_equal_issue_and_full_dates(self):
        answer = aggregate(self.run_sample()["rows"])
        summary = answer["summary"]
        self.assertEqual((summary["observed"], summary["observed_dates"], summary["incomplete"]), (3, 2, 2))
        self.assertEqual(summary["primary"]["delta_bp"], 0)
        self.assertEqual(summary["observed_equal_pair_weight"]["delta_bp"], F(-100, 3))
        self.assertEqual(summary["complete_only"]["delta_bp"], -100)
        self.assertEqual(summary["all_calendar_pairs_bound_bp"]["weight"], F(1, 4))
        self.assertEqual([row["remaining_delta_bp"] for row in answer["leave_one"]], [100, -100])

    def test_unknown_with_endpoints_and_incomplete_rows_cannot_gain_y(self):
        rows = self.run_sample()["rows"]
        unavailable = find(rows, signal="2020-02-28", security_id="Y")
        last = find(rows, signal="2020-03-31", security_id="X")
        self.assertEqual((unavailable["status"], unavailable["y"], unavailable["delta_bp"]), ("UNKNOWN", "UNKNOWN", "UNKNOWN"))
        self.assertEqual((last["status"], last["y"], last["exit"]), ("INCOMPLETE", "UNKNOWN", "UNKNOWN"))

    def test_duplicate_and_missing_forecasts_are_integrity_stops(self):
        original = self.forecasts.pop()
        answer = self.run_sample()
        self.assertEqual(answer["status"], "STOP")
        self.assertEqual(answer["issues"][0]["key"], "forecasts.csv/2020-03-31/Y/boosted_market")
        self.forecasts.extend((original, original.copy()))
        answer = self.run_sample()
        self.assertEqual(answer["status"], "STOP")
        self.assertEqual(answer["issues"][0]["reason"], "повтор прогноза")

    def test_late_training_exit_is_stop(self):
        self.forecasts[0]["last_train_exit"] = self.forecasts[0]["signal"]
        answer = self.run_sample()
        self.assertEqual(answer["status"], "STOP")
        self.assertEqual(answer["issues"][0]["reason"], "последний обучающий выход не предшествует сигналу")

    def test_quantile_crossing_is_stop(self):
        self.forecasts[0]["q05"] = "0.3"
        answer = self.run_sample()
        self.assertEqual(answer["status"], "STOP")
        self.assertEqual(answer["issues"][0]["reason"], "квантили пересекаются")

    def test_stitch_price_conflict_is_stop(self):
        target = find(self.panel, signal="2020-02-28", security_id="X")
        target["entry_usd"] = "109.01"
        answer = self.run_sample()
        self.assertEqual(answer["status"], "STOP")
        self.assertEqual(answer["issues"][0]["key"], "panel.csv/2020-01-31/X/exit_usd")

    def test_malformed_conditional_rights_are_not_zero(self):
        self.panel[0]["known_rights_usd"] = "UNKNOWN"
        answer = self.run_sample()
        self.assertEqual(answer["status"], "STOP")
        self.assertEqual(answer["issues"][0]["key"], "panel.csv/2020-01-31/X/known_rights_usd")


class DiagnosticTests(unittest.TestCase):
    def test_inclusive_central_intervals_and_equal_endpoints(self):
        def row(lo, hi):
            obs = Observation("2020-01-31", "X", 1, "2020-02-03", "2020-03-02", "2020-02-28",
                              "CONDITIONAL", "NONE", None, None, F(0))
            return row_metrics(obs, (lo, (lo + hi) / 2, hi), (lo, (lo + hi) / 2, hi))

        records = [row(F(0), F(1, 10)), row(F(-1, 10), F(0)), row(F(0), F(0)), row(F(1, 10), F(1, 5))]
        self.assertEqual([row["h_bucket"] for row in records],
                         ["LOWER_BOUNDARY", "UPPER_BOUNDARY", "BOTH_BOUNDARIES", "BELOW"])
        self.assertEqual(coverage_counts(records, "h"), dict(hit=3, below=1, above=0, equal_lo=2,
                                                              equal_hi=2, boundary=3, common_width_hit=3))

    def test_missing_uses_same_outcome_for_both_methods_and_all_levels(self):
        h = tuple(map(F, ("-0.2", "0", "0.2")))
        b = tuple(map(F, ("-0.3", "0.1", "0.4")))
        obs = Observation("2020-01-31", "X", 1, "2020-02-03", "2020-03-02", "2020-02-28",
                          "UNKNOWN", "PRICE", None, None, None)
        bounds = missing_range(row_metrics(obs, h, b))
        self.assertEqual((bounds["lo_bp"], bounds["hi_bp"]), (F(-2350, 3), F(650, 3)))
        self.assertEqual((bounds["lower_witness_y"], bounds["upper_witness_y"]), (F(2, 5), F(-1, 5)))
        tail = (sum(level_losses(F(10), b)) - sum(level_losses(F(10), h))) / 3
        self.assertEqual(tail, bounds["lo_bp"])


class PublishedTests(unittest.TestCase):
    def test_published_panel_coverage_quantiles_and_month_sensitivity(self):
        report = analyze(ROOT / "research/hq_reviews/r66/observations", ROOT / "research/hq_reviews/r25/results/astra/forecasts.csv",
                         ROOT / "nonexistent-matrices")
        self.assertEqual(report["status"], "OK")
        self.assertEqual(len(report["rows"]), 192)
        tables = aggregate(report["rows"])
        summary = tables["summary"]
        self.assertEqual((summary["observed"], summary["unknown"], summary["incomplete"], len(summary["complete_dates"])),
                         (174, 2, 16, 9))
        baseline = summary["primary"]["delta_bp"]
        self.assertEqual(sum(summary["quantile_contributions"].values()), baseline)
        self.assertEqual(sum(row["contribution_bp"] for row in tables["months"] if row["observed"]), baseline)
        self.assertLess(baseline, 0)
        self.assertLess(summary["complete_only"]["delta_bp"], 0)
        self.assertGreater(summary["complete_only"]["d50_bp"], 0)
        self.assertGreater(find(tables["leave_one"], omitted_signal="2020-03-31")["remaining_delta_bp"], 0)
        self.assertEqual(summary["median_reversals"], ["2019-12-31", "2020-01-31", "2020-08-31", "2020-10-30"])
        self.assertLess(summary["all_calendar_pairs_bound_bp"]["upper"], 0)
        h = find(tables["coverage"], signal="ALL_DATES", model="H")
        b = find(tables["coverage"], signal="ALL_DATES", model="B")
        self.assertEqual((h["hit_count"], b["hit_count"], h["below_count"], b["below_count"]), (148, 148, 13, 18))
        self.assertLess(b["width_bp"], h["width_bp"])
        self.assertEqual((h["common_width_hit_count"], b["common_width_hit_count"]), (140, 144))
        self.assertEqual(find(tables["width_groups"], width_relation="B_WIDER")["b_only"], 8)
        self.assertEqual(find(tables["width_groups"], width_relation="B_NARROWER")["h_only"], 8)
        self.assertEqual(find(tables["forecast_repeats"], signal="2019-12-31")["unique_h"], 1)


if __name__ == "__main__":
    unittest.main()
