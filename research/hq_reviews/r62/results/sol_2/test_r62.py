import csv
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from adapter import (
    HORIZON, MODELS, START, analyze, concentration, deepest, drawdowns, episode_row, load_calendar, paired_results,
)
from run import END, FIXED, run
from synthetic import exercise, write_panel


def points(values):
    return [(i, f"2020-01-{i+1:02d}", w) for i, w in enumerate(values)]


class FormulaTests(unittest.TestCase):
    def test_equal_high_latest_first_tied_trough_first_recovery(self):
        source = points([100, 110, 110, 90, 90, 100, 110, 108, 115])
        obs, episodes = drawdowns(source)
        first = episodes[0]
        self.assertEqual(len(episodes), 2)
        self.assertEqual(first["peak"], source[2])
        self.assertEqual(first["trough"], source[3])
        self.assertEqual(first["recovery"], source[6])
        self.assertEqual(first["area"], Fraction(5, 11))
        record = episode_row("H", "daily", first)
        self.assertEqual(record["daily_underwater_sessions"], 3)
        self.assertEqual(record["elapsed_sessions"], 4)
        self.assertEqual(record["sessions_from_trough_to_recovery"], 3)
        self.assertEqual(obs[6][2], 0)

    def test_open_episode_has_observed_duration_and_no_invented_recovery(self):
        source = points([100, 95, 90, 90, 92])
        _, episodes = drawdowns(source)
        self.assertEqual(len(episodes), 1)
        row = episode_row("H", "daily", episodes[0])
        self.assertEqual(row["trough"], source[2][1])
        self.assertEqual(row["observed_end"], source[-1][1])
        self.assertIsNone(row["recovery"])
        self.assertIsNone(row["sessions_from_trough_to_recovery"])
        self.assertEqual(row["sessions_after_trough_observed"], 2)
        self.assertEqual(row["area_pp_sessions"], "33.000000000")

    def test_sparse_duration_is_measured_in_original_sessions(self):
        sparse = [(0, "2020-01-02", 110), (6, "2020-01-10", 100), (10, "2020-01-16", 90), (20, "2020-01-31", 110)]
        _, entries = drawdowns(sparse)
        row = episode_row("B", "weekly", entries[0])
        self.assertEqual(row["elapsed_sessions"], 20)
        self.assertEqual(row["sessions_to_trough"], 10)
        self.assertEqual(row["sampled_underwater_closes"], 2)
        self.assertIsNone(row["daily_underwater_sessions"])
        self.assertIsNone(row["area_pp_sessions"])

    def test_pair_identity_both_bases_and_zero_drawdown_case(self):
        lines = {"H": points([100, 120, 100, 115, 110]), "B": points([100, 110, 116, 100, 112]),
                 "M": points([100, 101, 102, 103, 103])}
        worst = {m: deepest(values, drawdowns(values)[1]) for m, values in lines.items()}
        rows = paired_results(lines, worst)
        self.assertEqual(len(rows), 6)
        self.assertEqual(worst["M"]["peak"], lines["M"][0])
        for row in rows:
            gap = Fraction(row["gap_ratio"])
            same = Fraction(row["same_interval_ratio"])
            timing = Fraction(row["timing_ratio"])
            self.assertEqual(gap, same + timing)
            self.assertTrue(timing <= 0 if row["basis"] == row["pair"][0] else timing >= 0)
        self.assertEqual(rows[0]["gap_ratio"], str(Fraction(16, 116) - Fraction(20, 120)))

    def test_concentration_equal_threshold_has_no_excess(self):
        exact = {"nav": 1000, "equity": 800, "values": {str(i): 100 for i in range(8)}}
        stock, first, issue, excess = concentration(exact)
        self.assertEqual((stock, issue), (Fraction(4, 5), Fraction(1, 10)))
        self.assertEqual(first, "0")
        self.assertEqual(excess, [])
        exact["values"]["0"] = 101
        exact["equity"] = 801
        self.assertEqual(concentration(exact)[-1], ["0"])


class QuarterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.study = analyze(ROOT / FIXED, END)

    def test_counts_and_depths_on_saved_panel(self):
        observed = self.study
        self.assertEqual((observed["status"], observed["end"]), ("OK", END))
        daily = observed["rows"]["daily"]
        self.assertEqual(len(daily), 189)
        self.assertEqual(sum(r["submitted"] for r in daily), 105)
        self.assertEqual(sum(r["filled"] for r in daily), 85)
        for model, depth, peak, duration in (("H", "11.721224234", "2020-01-28", 44),
                                             ("B", "9.714675697", "2020-02-14", 31),
                                             ("M", "11.084659842", "2020-01-28", 44)):
            result = observed["summary"]["models"][model]
            self.assertEqual((result["max_drawdown_pct"], result["peak"], result["trough"]),
                             (depth, peak, "2020-03-23"))
            self.assertEqual(result["worst_episode_elapsed_sessions"], duration)
            self.assertEqual(result["worst_episode_sessions_after_trough"], 6)
            self.assertIsNone(result["recovery"])

    def test_week_and_month_miss_daily_dip_and_only_week_is_partial(self):
        rows = self.study["rows"]
        by_scale = {(r["model"], r["scale"]): r for r in rows["sampling"]}
        for model in MODELS:
            self.assertEqual((by_scale[model, "weekly"]["trough"], by_scale[model, "monthly"]["trough"]),
                             ("2020-03-20", END))
            for scale in ("weekly", "monthly"):
                self.assertFalse(by_scale[model, scale]["daily_worst_trough_observed"])
        partial = [r for r in rows["sample_dates"] if r["partial_edge"]]
        self.assertEqual([(r["scale"], r["last_observed"], r["last_in_pinned_calendar"]) for r in partial],
                         [("weekly", END, "2020-04-03")])
        missed = {r["daily_trough"] for r in rows["missed_troughs"]}
        self.assertIn("2020-03-23", missed)
        self.assertEqual(by_scale["B", "monthly"]["elapsed_sessions"], 41)

    def test_windows_turnover_normalization_and_excess_closes(self):
        lookup = {(r["model"], r["signal"]): r for r in self.study["rows"]["windows"]}
        jan = lookup["B", START]
        march = lookup["B", "2020-02-28"]
        self.assertEqual(jan["closes_stock_over_80"], 3)
        self.assertEqual(march["closes_issue_over_10"], 12)
        self.assertEqual(jan["turnover_micro"], jan["buy_micro"] + jan["sell_micro"])
        self.assertEqual(jan["turnover_pct_signal_nav"], "79.412540000")
        self.assertEqual(sum(row["turnover_micro"] for row in lookup.values()),
                         sum(row["turnover_micro"] for row in self.study["rows"]["daily"]))

    def test_only_initial_close_is_a_valid_prefix(self):
        opening = analyze(ROOT / FIXED, START)
        self.assertEqual((opening["status"], opening["end"]), ("OK", START))
        self.assertEqual(opening["summary"]["sessions_per_book"], 0)
        self.assertEqual(opening["rows"]["windows"], [])
        self.assertEqual(opening["rows"]["episodes"], [])


class InputTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.folder = self.root / "panel"
        self.dates, _ = load_calendar()
        write_panel(self.folder, self.dates[:45])

    def change(self, name, mutate):
        file = self.folder / (name + ".csv")
        with file.open(encoding="utf-8", newline="") as src:
            reader = csv.DictReader(src)
            header, rows = reader.fieldnames, list(reader)
        mutate(rows)
        with file.open("w", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, header, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def test_full_artificial_year_and_isolated_B_break(self):
        report = exercise(self.root)
        self.assertEqual(report["full"]["end"], HORIZON)
        self.assertEqual(report["full"]["common_daily_rows"], 759)
        failure = report["single_book_break"]
        self.assertEqual((failure["status"], failure["end"]), ("UNKNOWN", "2020-05-22"))
        self.assertEqual(failure["issues"][0]["key"], "daily/B/2020-05-26")

    def test_corrupted_future_amounts_are_outside_requested_end(self):
        end = self.dates[5]
        normal = analyze(self.folder, end)
        self.assertEqual(normal["status"], "OK")
        self.assertEqual(normal["rows"]["windows"][0]["last_observed"], end)
        self.assertTrue(normal["rows"]["windows"][0]["partial"])

        def poison(rows, field):
            for row in rows:
                if row["date"] > end:
                    row[field] = "повреждено"

        self.change("daily", lambda rows: poison(rows, "nav"))
        self.change("positions", lambda rows: poison(rows, "cents"))
        self.change("orders", lambda rows: rows.append({**rows[0], "date": self.dates[6], "fill": "повреждено"}))
        self.assertEqual(analyze(self.folder, end), normal)

    def test_duplicate_day_key_stops_before_incomplete_frame(self):
        when = self.dates[3]
        self.change("daily", lambda rows: rows.append(next(r.copy() for r in rows
                                                          if (r["model"], r["date"]) == ("B", when))))
        result = analyze(self.folder, self.dates[7])
        self.assertEqual((result["status"], result["end"]), ("STOP", self.dates[2]))
        self.assertEqual(result["issues"][0]["key"], f"daily/B/{when}")

    def test_missing_session_does_not_skip_to_next_close(self):
        when = self.dates[3]

        def drop(rows):
            rows[:] = [r for r in rows if r["date"] != when]

        self.change("daily", drop)
        result = analyze(self.folder, self.dates[7])
        self.assertEqual((result["status"], result["end"]), ("UNKNOWN", self.dates[2]))
        self.assertEqual(result["issues"][0]["key"], f"daily/H/{when}")

    def test_missing_positive_position_price_has_own_key(self):
        when = self.dates[3]

        def blank(rows):
            next(r for r in rows if (r["model"], r["date"]) == ("B", when))["cents"] = ""

        self.change("positions", blank)
        result = analyze(self.folder, self.dates[7])
        self.assertEqual((result["status"], result["end"]), ("UNKNOWN", self.dates[2]))
        self.assertEqual(result["issues"][0]["key"], f"positions/B/{when}/SYN.A/cents")

    def test_zero_fill_with_unavailable_quote_keeps_the_refused_order(self):
        when = self.dates[1]

        def add(rows):
            rows.append({"model": "H", "signal": START, "date": when, "security_id": "SYN.REFUSED",
                         "order": 2, "limit_cents": 10_000, "close_cents": "", "fill": 0, "fee_micro": 0})

        self.change("orders", add)
        result = analyze(self.folder, when)
        self.assertEqual(result["status"], "OK")
        today = next(r for r in result["rows"]["daily"] if (r["model"], r["date"]) == ("H", when))
        self.assertEqual((today["submitted"], today["filled"], today["turnover_micro"]), (2, 1, 500_000_000))

    def test_outside_or_non_session_boundary_stops(self):
        for end in ("2020-12-31", "2020-02-30", "2020-03-29"):
            result = analyze(self.folder, end)
            self.assertEqual((result["status"], result["end"]), ("STOP", None))
            self.assertEqual(result["issues"][0]["key"], "end")


class ReplayTests(unittest.TestCase):
    def test_output_is_byte_identical_and_svg_parses(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "repeat"
            self.assertEqual(run(ROOT, out), 0)
            self.assertEqual({f.name: f.read_bytes() for f in out.iterdir()},
                             {f.name: f.read_bytes() for f in (HERE / "output").iterdir()})
            state = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(state["annual_slots"]["used"], 0)
            drawing = ElementTree.parse(out / "figure.svg")
            self.assertEqual(len(drawing.findall(".//{http://www.w3.org/2000/svg}polyline")), 3)
            bad = Path(temp) / "unknown"
            self.assertEqual(run(Path(temp), bad), 2)
            self.assertEqual(json.loads((bad / "status.json").read_text(encoding="utf-8"))["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
