import csv
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from adapter import analyze


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
FIXED = REPO / "research/hq_reviews/r62/fixed"
PANEL_END = "2020-03-31"


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def write_rows(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class CalendarTest(unittest.TestCase):
    def setUp(self):
        stack = TemporaryDirectory()
        self.addCleanup(stack.cleanup)
        self.folder = Path(stack.name)

    def test_pinned_orders_reconcile_and_costs_are_exact(self):
        result = analyze(FIXED, PANEL_END)
        self.assertEqual((result["status"], result["end"], result["issues"]), ("OK", "2020-03-31", []))
        self.assertEqual((result["summary"]["submitted_orders"], result["summary"]["common_dates"]), (105, 63))
        orders = result["rows"]["order_book.csv"]
        self.assertEqual(len(orders), 315)
        self.assertEqual(len(result["rows"]["order_levels.csv"]), 1575)
        for row in orders:
            self.assertEqual(row["unfilled"], sum(row[key] for key in ("close_limit_unfilled",
                             "first_level_limit_unfilled", "deeper_limit_unfilled", "depth_unfilled")))
            self.assertEqual(row["filled"], row["first_level_filled"] + row["deeper_filled"])
            self.assertEqual(row["close_loss_cents"], row["first_level_cents"] + row["best_loss_cents"])
            self.assertEqual(row["all_in_cost_micro"], 10_000 * row["close_loss_cents"] + row["fee_micro"])
            if not row["filled"]:
                self.assertIsNone(row["vwap_cents"])
                self.assertEqual(row["reason"], "CLOSE_OUTSIDE_LIMIT")
        shallow = [row for row in orders if row["first_level_base_shares"] == 5]
        self.assertEqual(sum(row["filled"] > 0 and row["unfilled"] > 0 for row in shallow), 32)
        self.assertEqual(sum(row["filled"] == 0 for row in shallow), 20)
        pairs = result["rows"]["pair_totals.csv"]
        sample, = (row for row in pairs if (row["scope"], row["pair"], row["side"], row["first_level_base_shares"])
                   == ("PERIOD", "B-H", "buy", 25))
        self.assertEqual((sample["delta_filled"], sample["delta_all_in_cost_micro"]), (-210, -4_576_164))
        json.dumps(result, allow_nan=False)

    def test_all_accounts_missing_on_open_session_stops_before_it(self):
        missing = "2020-01-15"
        daily = read_rows(FIXED / "daily.csv")
        self.assertEqual(len([row for row in daily if row["date"] == missing]), 3)
        self.assertFalse(any(row["date"] == missing for row in read_rows(FIXED / "orders.csv")))
        write_rows(self.folder / "daily.csv", [row for row in daily if row["date"] != missing])
        copyfile(FIXED / "orders.csv", self.folder / "orders.csv")

        prior = analyze(self.folder, "2020-01-14")
        stopped = analyze(self.folder, PANEL_END)
        self.assertEqual((prior["status"], prior["end"], prior["issues"]), ("OK", "2020-01-14", []))
        self.assertEqual((stopped["status"], stopped["end"]), ("UNKNOWN", "2020-01-14"))
        self.assertEqual(stopped["issues"], [{"key": "daily/2020-01-15/B,H,M", "reason": "MISSING_COMMON_ACCOUNT"}])
        self.assertEqual(stopped["rows"], prior["rows"])

    def test_extra_non_session_in_either_table_stops_only_within_requested_cutoff(self):
        for name in ("daily.csv", "orders.csv"):
            with self.subTest(table=name):
                copyfile(FIXED / "daily.csv", self.folder / "daily.csv")
                copyfile(FIXED / "orders.csv", self.folder / "orders.csv")
                rows = read_rows(self.folder / name)
                write_rows(self.folder / name, [*rows, {**rows[0], "date": "2020-01-18"}])

                prior = analyze(self.folder, "2020-01-17")
                stopped = analyze(self.folder, "2020-01-18")
                self.assertEqual((prior["status"], prior["end"], prior["issues"]), ("OK", "2020-01-17", []))
                self.assertEqual((stopped["status"], stopped["end"]), ("STOP", "2020-01-17"))
                self.assertEqual(stopped["issues"], [{
                    "key": f"{Path(name).stem}/2020-01-18", "reason": "NON_SESSION_DATE",
                }])
                self.assertEqual(stopped["rows"], prior["rows"])

    def test_anchor_is_required_and_clean_weekend_ends_at_last_session(self):
        initial = analyze(FIXED, "2019-12-31")
        self.assertEqual((initial["status"], initial["end"], initial["summary"]["common_dates"]),
                         ("OK", "2019-12-31", 1))
        self.assertEqual(initial["summary"]["submitted_orders"], 0)
        weekend = analyze(FIXED, "2020-01-19")
        self.assertEqual((weekend["status"], weekend["end"]), ("OK", "2020-01-17"))

        daily = read_rows(FIXED / "daily.csv")
        write_rows(self.folder / "daily.csv", [row for row in daily if row["date"] != "2019-12-31"])
        copyfile(FIXED / "orders.csv", self.folder / "orders.csv")
        missing = analyze(self.folder, "2020-01-02")
        self.assertEqual((missing["status"], missing["end"]), ("UNKNOWN", None))
        self.assertEqual(missing["issues"], [{"key": "daily/2019-12-31/B,H,M", "reason": "MISSING_COMMON_ACCOUNT"}])

    def test_standalone_import_and_no_source_fallback(self):
        spec = spec_from_file_location("hq_role_sol_4", HERE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("missing role adapter")
        imported = module_from_spec(spec)
        spec.loader.exec_module(imported)
        result = imported.analyze(self.folder, "2020-03-31")
        self.assertEqual((result["status"], result["end"]), ("UNKNOWN", None))
        self.assertEqual(result["issues"], [{"key": "daily.csv", "reason": "MISSING_FILE"}])


if __name__ == "__main__":
    unittest.main()
