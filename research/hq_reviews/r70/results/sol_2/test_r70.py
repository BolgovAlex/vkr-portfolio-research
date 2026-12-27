import csv
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import accounts as a
import run


ROOT = Path(__file__).resolve().parents[5]


class Arithmetic(unittest.TestCase):
    def test_drawdown_includes_start_and_leaves_open_episode_unrecovered(self):
        closes = (100, 90, 90, 100, 100, 80, 85)
        dates = tuple(date(2020, 1, n) for n in (2, 3, 6, 8, 9, 10, 13))
        recovered, open_episode = a.drawdowns(closes)
        self.assertEqual(recovered, a.Drawdown(0, 1, 3, Fraction(1, 10)))
        self.assertEqual(open_episode, a.Drawdown(4, 5, None, Fraction(1, 5)))
        closed = a.episode_fields(recovered, dates)
        self.assertEqual((closed["peak_to_recovery_sessions"], closed["peak_to_recovery_days"]), (3, 6))
        opened = a.episode_fields(open_episode, dates)
        self.assertEqual((opened["recovery_date"], opened["peak_to_recovery_sessions"], opened["observed_peak_sessions"]),
                         ("UNKNOWN", "UNKNOWN", 2))
        self.assertEqual(a.drawdowns((100, 100, 101)), [])

    def test_gap_five_points_is_inclusive(self):
        start, middle, end = (date(2020, 1, i) for i in (2, 3, 6))
        book = {
            "summary": {"last_date": end}, "path": {start: a.START, middle: a.START, end: a.START},
            "signals": (start,), "problems": [],
        }
        comparator = a.Book(**book, episodes=[a.Drawdown(0, 1, 2, Fraction(1, 10))])
        for depth, expected in ((Fraction(3, 20), "YES"), (Fraction(150_001, 1_000_000), "NO")):
            subject = a.Book(**book, episodes=[a.Drawdown(0, 1, 2, depth)])
            row = a.pair_row(2020, "B", "M", subject, comparator)
            self.assertEqual(row["within_plus_5pp"], expected)

    def test_comparison_earliest_tied_abs_max_and_archive_only_change(self):
        days = [date.fromisoformat(d) for d in ("2019-12-31", "2020-01-02", "2020-01-03", "2020-12-30", "2020-12-31")]
        balances = [a.START._replace(nav=a.DOLLARS + offset, cash=a.DOLLARS + offset) for offset in (0, -2, 2, 0, 5)]
        archive = dict(zip(days, balances))
        current = dict.fromkeys(days[:-1], a.START)
        nav, _, pending, *_ = a.compare_versions(archive, current, "H")
        self.assertEqual((nav["first_nonzero_date"], nav["first_nonzero_delta_usd"]), (days[1], -2))
        self.assertEqual((nav["max_date"], nav["max_delta_usd"], nav["max_abs_delta_usd"]), (days[1], -2, 2))
        self.assertEqual((nav["last_delta_usd"], nav["archive_only_change_usd"], nav["common_marks"]), (0, 5, 4))
        self.assertEqual((pending["nonzero_marks"], pending["first_nonzero_delta_usd"]), (0, "NOT_APPLICABLE"))
        incomplete = dict.fromkeys((days[0], days[1], date(2020, 1, 6), days[-2]), a.START)
        with self.assertRaises(a.Finding) as rejection:
            a.compare_versions(archive, incomplete, "H")
        self.assertEqual(rejection.exception.details["status"], "STOP")


class PinnedInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        contents, _ = run.inputs(ROOT)
        cls.data = run.tables_from(contents)
        cls.tables, cls.issues, cls.years, cls.models = run.analyze(cls.data)

    def test_archives_have_shared_dates_and_separate_starts(self):
        self.assertEqual((self.issues, self.years, self.models), ([], [2019, 2020, 2021], ["H", "B", "M"]))
        rows = self.tables["accounts"]
        self.assertEqual((len(rows), sum(row["marks"] for row in rows), sum(row["signals"] for row in rows)), (9, 2280, 108))
        self.assertEqual([sum(row["year"] == year for row in self.tables["calendar"]) for year in a.YEARS], [253, 254, 253])
        for row in rows:
            self.assertEqual(row["start_nav_usd"], 100_000)
            self.assertEqual(row["max_abs_nav_residual_usd"], 0)
            self.assertEqual(row["max_abs_signal_delta_usd"], 0)
            self.assertEqual(row["max_abs_signal_position_count_delta"], 0)
            self.assertEqual(row["archive_source_status"], "ABSENT" if row["year"] == 2020 else "complete")

    def test_first_discrepancy_and_maximum_are_reported_separately(self):
        data = deepcopy(self.data)
        h = [row for row in data["daily"] if (row["year"], row["model"]) == ("2019", "H")]
        for i, adjustment in ((1, 2), (2, 3)):
            h[i]["settled_cash_usd"] = str(Decimal(h[i]["settled_cash_usd"]) + adjustment)
        tables, issues, years, models = run.analyze(data)
        summary = tables["accounts"][0]
        self.assertEqual((summary["status"], summary["max_abs_nav_residual_usd"], summary["first_problem_delta"]), ("STOP", 3, -2))
        self.assertEqual(summary["first_problem"], f"2019/H/{h[1]['date']}/NAV_minus_components_usd")
        self.assertEqual((years, models, len(issues)), ([2020, 2021], ["H", "B", "M"], 3))

    def test_signal_cash_and_missing_position_are_detected(self):
        data = deepcopy(self.data)
        signal = next(row for row in data["signals"] if row["year"] == "2019" and row["model"] == "H" and row["signal"] == "2019-01-31")
        signal["settled_cash_usd"] = str(Decimal(signal["settled_cash_usd"]) + Decimal("0.01"))
        data["positions"].pop(0)
        tables, _, _, _ = run.analyze(data)
        h = tables["accounts"][0]
        self.assertEqual((h["status"], h["max_abs_signal_delta_usd"], h["max_abs_signal_position_count_delta"]),
                         ("STOP", Decimal("0.01"), 1))

    def test_gap_components_signs_and_conventions(self):
        for row in self.tables["pairs"]:
            self.assertEqual(row["delta_nav_usd"], sum(row[f"delta_{name}_usd"] for name in a.NAMES[1:]))
            self.assertEqual(row["within_plus_5pp"], "YES")
        b_m = [row for row in self.tables["pairs"] if row["pair"] == "B-M"]
        self.assertEqual([row["delta_nav_usd"] for row in b_m], list(map(Decimal, ("-1849.101633", "3546.165276", "-2486.709391"))))
        self.assertEqual([row["drawdown_gap_sign"] for row in b_m], ["negative", "negative", "positive"])
        h = next(row for row in self.tables["accounts"] if (row["year"], row["model"]) == (2020, "H"))
        b = next(row for row in self.tables["accounts"] if (row["year"], row["model"]) == (2019, "B"))
        self.assertEqual((h["peak_to_recovery_sessions"], h["trough_to_recovery_sessions"], b["recovery_status"]), (53, 15, "UNKNOWN"))

    def test_version_points_and_last_day(self):
        versions = {(row["model"], row["field"]): row for row in self.tables["versions"]}
        self.assertEqual(len(versions), 15)
        h, b, m = (versions[model, "nav"] for model in a.MODELS)
        self.assertEqual((h["max_date"], h["max_delta_usd"]), (date(2020, 3, 23), Decimal("100.013844")))
        self.assertEqual((b["first_nonzero_date"], b["first_nonzero_delta_usd"]), (date(2020, 5, 1), Decimal("-0.017049")))
        self.assertEqual(b["last_delta_usd"] - m["last_delta_usd"], Decimal("-2.140435"))
        self.assertEqual(b["archive_only_change_usd"] - m["archive_only_change_usd"], Decimal("-540.56"))
        for model in a.MODELS:
            nav = versions[model, "nav"]
            self.assertEqual((nav["common_marks"], nav["last_date"], nav["r68_on_archive_only_date_status"]),
                             (253, date(2020, 12, 30), "UNKNOWN"))
            for name in ("first_delta_usd", "last_delta_usd", "archive_only_change_usd"):
                self.assertEqual(nav[name], sum(versions[model, field][name] for field in a.NAMES[1:]))

    def test_unknown_missing_inventory_and_stop_changed_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(run.run(root, root / "missing")["status"], "UNKNOWN")
            inventory = root / run.ROLES
            inventory.parent.mkdir(parents=True)
            inventory.write_text("changed", encoding="utf-8")
            self.assertEqual(run.run(root, root / "changed")["status"], "STOP")

    def test_byte_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, two = Path(tmp) / "one", Path(tmp) / "two"
            for target in (one, two):
                self.assertEqual(run.run(ROOT, target)["status"], "OK")
            self.assertEqual({p.name: p.read_bytes() for p in one.iterdir()},
                             {p.name: p.read_bytes() for p in two.iterdir()})
            state = json.loads((one / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((state["current_2020_12_31"], state["new_run_admission"]), ("UNKNOWN", "NOT_GRANTED"))
            with (one / "versions.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 15)


if __name__ == "__main__":
    unittest.main()
