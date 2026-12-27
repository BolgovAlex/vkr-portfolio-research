import csv
from datetime import date, timedelta
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from adapter import DAILY_FIELDS, MODELS, ORDER_FIELDS, analyze


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def write_csv(folder, filename, fields, rows):
    with (folder / filename).open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=sorted(fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def order(model, before, day, shares=100, close=10000, limit=10005):
    return {"model": model, "signal": before, "date": day, "security_id": "SYNTHETIC.X",
            "order": shares, "close_cents": close, "limit_cents": limit, "fill": shares,
            "fee_micro": abs(shares) * close * 3}


def accounts(days, declarations):
    rows = []
    for day in days:
        for model in MODELS:
            orders = [row for row in declarations if row["date"] == day and row["model"] == model]
            totals = {field: 0 for field in DAILY_FIELDS - {"date", "model"}}
            totals["fee"] = sum(row["fee_micro"] for row in orders)
            for row in orders:
                side = "buy" if row["fill"] > 0 else "sell"
                totals[side] += abs(row["fill"]) * row["close_cents"] * 10_000
            rows.append({"model": model, "date": day, **totals})
    return rows


def write_panel(folder, days, declarations, daily=None):
    if daily is None:
        daily = accounts(days, declarations)
    write_csv(folder, "daily.csv", DAILY_FIELDS, daily)
    write_csv(folder, "orders.csv", ORDER_FIELDS, declarations)
    write_csv(folder, "positions.csv", ("model", "date", "security_id", "shares", "cents"), [])
    write_csv(folder, "events.csv", ("model", "date", "security_id", "origin", "action", "amount_micro"), [])


class PanelTest(unittest.TestCase):
    def setUp(self):
        stack = TemporaryDirectory()
        self.addCleanup(stack.cleanup)
        self.folder = Path(stack.name)
        self.days = ["2019-12-31", "2020-01-02", "2020-01-03"]

    def test_pinned_orders_reconcile_and_costs_are_exact(self):
        result = analyze(REPO / "research/hq_reviews/r62/fixed", "2020-03-31")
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

    def test_same_ladder_for_each_book_and_inclusive_one_cent_limit(self):
        initial, day, _ = self.days
        declarations = [order(model, initial, day) for model in MODELS]
        write_panel(self.folder, self.days, declarations)
        result = analyze(self.folder, day)
        self.assertEqual((result["status"], result["end"]), ("OK", day))
        rows = [row for row in result["rows"]["order_book.csv"] if row["first_level_base_shares"] == 5]
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual((row["filled"], row["unfilled"]), (75, 25))
            self.assertEqual(Fraction(row["vwap_cents"]), Fraction(30011, 3))
        self.assertTrue(all(row["delta_all_in_cost_micro"] == 0 for row in result["rows"]["pair_by_key.csv"]))
        no_touch = order("B", initial, day, limit=10000)
        write_panel(self.folder, self.days, [no_touch])
        result = analyze(self.folder, day)
        first = result["rows"]["order_book.csv"][0]
        self.assertEqual((first["filled"], first["first_level_limit_unfilled"], first["reason"]),
                         (0, 100, "FIRST_LEVEL_OUTSIDE_LIMIT"))
        self.assertIsNone(first["vwap_cents"])

    def test_missing_account_discards_incomplete_day_and_reports_previous_endpoint(self):
        initial, day, end = self.days
        declarations = [order("B", initial, day)]
        rows = [row for row in accounts(self.days, declarations) if (row["date"], row["model"]) != (end, "H")]
        write_panel(self.folder, self.days, declarations, rows)
        result = analyze(self.folder, end)
        self.assertEqual((result["status"], result["end"]), ("UNKNOWN", day))
        self.assertEqual(result["issues"], [{"key": f"daily/{end}/H", "reason": "MISSING_COMMON_ACCOUNT"}])
        self.assertTrue(all(row["date"] == day for row in result["rows"]["order_book.csv"]))

    def test_missing_quote_is_unknown_and_duplicate_submission_is_stop(self):
        initial, day, end = self.days
        declaration = order("B", initial, day)
        daily = accounts(self.days, [declaration])
        write_panel(self.folder, self.days, [{**declaration, "close_cents": ""}], daily)
        unknown = analyze(self.folder, end)
        self.assertEqual((unknown["status"], unknown["end"]), ("UNKNOWN", initial))
        self.assertEqual(unknown["issues"], [{"key": f"orders/{day}/B/SYNTHETIC.X/close_cents",
                                              "reason": "MISSING_VALUE"}])
        write_panel(self.folder, self.days, [declaration, declaration], daily)
        conflict = analyze(self.folder, end)
        self.assertEqual((conflict["status"], conflict["end"]), ("STOP", initial))
        self.assertEqual(conflict["issues"][0]["reason"], "DUPLICATE_KEY")

    def test_inconsistent_common_close_and_missing_fill_are_detected(self):
        initial, day, end = self.days
        b, h = order("B", initial, day), order("H", initial, day, close=10001)
        write_panel(self.folder, self.days, [b, h])
        conflict = analyze(self.folder, end)
        self.assertEqual((conflict["status"], conflict["end"]), ("STOP", initial))
        self.assertEqual(conflict["issues"][0]["reason"], "CLOSE_NOT_COMMON_ACROSS_BOOKS")
        write_panel(self.folder, self.days, [b], accounts(self.days, [b, h]))
        missing_order = analyze(self.folder, end)
        self.assertEqual((missing_order["status"], missing_order["end"]), ("STOP", initial))
        self.assertEqual(missing_order["issues"], [{"key": f"daily/{day}/H/buy", "reason": "ORDER_TOTAL_MISMATCH"}])

    def test_substantially_longer_prefix_ignores_later_conflict(self):
        start = date(2019, 12, 31)
        days = [(start + timedelta(days=index)).isoformat() for index in range(252)
                if (start + timedelta(days=index)).weekday() < 5]
        declarations = [order("B", days[i - 1], days[i]) for i in (1, 45, 98)]
        future = order("M", days[159], days[160])
        daily = accounts(days, [*declarations, future])
        write_panel(self.folder, days, [*declarations, future, future], daily)
        cut = analyze(self.folder, days[149])
        self.assertEqual((cut["status"], cut["end"]), ("OK", days[149]))
        self.assertEqual(cut["summary"]["common_dates"], 150)
        self.assertEqual(cut["summary"]["submitted_orders"], 3)
        full = analyze(self.folder, days[-1])
        self.assertEqual((full["status"], full["end"]), ("STOP", days[159]))
        self.assertEqual(full["issues"][0]["reason"], "DUPLICATE_KEY")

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
