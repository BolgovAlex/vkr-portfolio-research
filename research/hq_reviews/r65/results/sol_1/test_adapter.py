import csv
from datetime import date, timedelta
from fractions import Fraction as F
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import Defect, analyze, classify_exits


ROOT = HERE.parents[4]


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def find(rows, **keys):
    return next(row for row in rows if all(row[field] == value for field, value in keys.items()))


def artificial(months):
    tables = {"before.csv": [], "daily.csv": [], "positions.csv": [], "orders.csv": []}
    for month in range(1, months + 1):
        today = date(2021, month, 20)
        signal, execution = today.isoformat(), (today + timedelta(days=1)).isoformat()
        for model in ("H", "B", "M"):
            cash = 250_000_000 if model == "B" else 1_000_000_000
            reserve = {"H": 105_031_500, "B": 231_069_300, "M": 42_012_600}[model]
            if model == "B":
                trades = {"X01": (0, 5, 2, 10500, 10400, 2), "X02": (0, 4, 1, 2100, 2200, 0),
                          "EXIT": (1, 0, -1, 475, 500, -1)}
            elif model == "H":
                trades = {"X01": (0, 1, 1, 10500, 10000, 1)}
            else:
                trades = {"X02": (0, 2, 2, 2100, 2000, 2)}
            marks = {f"X{n:02d}": 2000 if n == 2 else 10000 for n in range(1, 17)}
            if model == "B":
                marks["EXIT"] = 500
            tables["daily.csv"].append(dict(model=model, date=signal, cash=cash, nav=1_000_000_000,
                                            equity=5_000_000 if model == "B" else 0))
            for sid, mark in sorted(marks.items()):
                held, goal, order, limit, close, fill = trades.get(sid, (0, 0, 0, "", 0, 0))
                tables["before.csv"].append(dict(model=model, signal=signal, security_id=sid, nav_micro=1_000_000_000,
                                                 cash_micro=cash, mark_cents=mark, held=held, rule="CELL", goal=goal,
                                                 order=order, limit_cents=limit, reserve_micro=reserve))
                if held:
                    tables["positions.csv"].append(dict(model=model, date=signal, security_id=sid, shares=held, cents=mark))
                if order:
                    tables["orders.csv"].append(dict(model=model, signal=signal, date=execution, security_id=sid, order=order,
                                                     limit_cents=limit, close_cents=close, fill=fill, fee_micro=abs(fill) * close * 3))
    return tables


class ArtificialTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tables = artificial(1)
        self.write()

    def write(self):
        for name, rows in self.tables.items():
            write_csv(self.root / name, rows)

    def test_exact_cash_neighborhood_exit_and_turnovers(self):
        answer = analyze(self.root, self.root)
        self.assertEqual(answer["status"], "OK")
        record = find(answer["rows"], model="B")
        self.assertEqual((record["turnover_goal_micro"], record["turnover_order_micro"], record["turnover_fill_micro"]),
                         (585_000_000, 225_000_000, 205_000_000))
        self.assertEqual((record["reserve_goal_micro"], record["reserve_micro"]), (609_182_700, 231_069_300))
        self.assertEqual((record["exits_known"], record["exits_fill_micro"], record["limit_refusals"]), (1, 5_000_000, 1))
        row = find(answer["security_rows"], model="B", security_id="X01")
        self.assertEqual((row["cash_min_for_order_micro"], row["cash_first_more_micro"], row["extra_cash_for_next_share_micro"]),
                         (243_673_080, 365_509_620, 115_509_620))
        self.assertEqual(F(row["scaled_target_change"]), F(5 * 250_000_000, 609_182_700))

    def test_signal_valuation_is_independent_of_later_price_at_same_fill(self):
        before = analyze(self.root, self.root)
        later = find(self.tables["orders.csv"], model="B", security_id="X01")
        later.update(close_cents=10025, fee_micro=2 * 10025 * 3)
        self.write()
        after = analyze(self.root, self.root)
        self.assertEqual((before["status"], after["status"]), ("OK", "OK"))
        self.assertEqual(before["pairs"], after["pairs"])
        self.assertNotEqual(find(before["rows"], model="B")["fee_micro"], find(after["rows"], model="B")["fee_micro"])
        self.assertEqual(find(before["rows"], model="B")["reserve_micro"], find(after["rows"], model="B")["reserve_micro"])

    def test_fill_outside_limit_invalidates_only_execution_stage(self):
        later = find(self.tables["orders.csv"], model="B", security_id="X01")
        later.update(close_cents=10501, fee_micro=2 * 10501 * 3)
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual((answer["status"], answer["issues"][0]["key"]), ("STOP", "orders/B/2021-01-20/X01"))
        row = find(answer["rows"], model="B")
        self.assertEqual(row["turnover_order_micro"], 225_000_000)
        self.assertIsNone(row["turnover_fill_micro"])

    def test_cash_cut_to_zero_keeps_derived_limit_and_first_cash_threshold(self):
        for row in self.tables["before.csv"]:
            if row["model"] != "B":
                continue
            row.update(cash_micro=0, reserve_micro=0)
            if row["order"] > 0:
                row.update(order=0, limit_cents="")
        find(self.tables["daily.csv"], model="B")["cash"] = 0
        self.tables["orders.csv"] = [row for row in self.tables["orders.csv"] if row["model"] != "B" or row["order"] < 0]
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual(answer["status"], "OK")
        row = find(answer["security_rows"], model="B", security_id="X01")
        self.assertEqual((row["target_limit_cents"], row["limit_cents"], row["cash_first_more_micro"], row["fill"]),
                         (10500, None, 121_836_540, 0))

    def test_missing_one_execution_leaves_known_package_and_other_fills(self):
        self.tables["orders.csv"].remove(find(self.tables["orders.csv"], model="B", security_id="X01"))
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual(answer["status"], "UNKNOWN")
        self.assertEqual(answer["issues"][0]["key"], "orders/B/2021-01-20/X01")
        book = find(answer["rows"], model="B")
        self.assertEqual(book["turnover_order_micro"], 225_000_000)
        self.assertIsNone(book["turnover_fill_micro"])
        self.assertEqual(find(answer["security_rows"], model="B", security_id="EXIT")["fill"], -1)
        pair = find(answer["pairs"], pair="B-M")
        self.assertIsNone(pair["distance_fill_bp"])
        self.assertIsNotNone(pair["distance_order_bp"])
        self.assertIsNotNone(find(answer["pair_security_rows"], pair="B-M", security_id="EXIT")["stock_gap_fill_bp"])
        self.assertEqual(find(answer["pairs"], pair="H-M")["fill_status"], "OK")

    def test_missing_execution_file_is_unknown_even_with_known_submission(self):
        (self.root / "orders.csv").unlink()
        answer = analyze(self.root, self.root)
        self.assertEqual((answer["status"], answer["issues"][0]["key"]), ("UNKNOWN", "orders.csv"))
        self.assertEqual(find(answer["rows"], model="B")["reserve_micro"], 231_069_300)
        self.assertIsNone(find(answer["rows"], model="B")["turnover_fill_micro"])

    def test_unmatched_execution_and_duplicate_are_stops(self):
        template = find(self.tables["orders.csv"], model="B", security_id="X01")
        duplicate = dict(template)
        self.tables["orders.csv"].append(duplicate)
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual((answer["status"], find(answer["pairs"], pair="B-M")["fill_status"]), ("STOP", "STOP"))
        self.assertEqual(find(answer["rows"], model="B")["turnover_order_micro"], 225_000_000)
        duplicate["security_id"] = "FOREIGN"
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual(answer["issues"][0]["key"], "orders/B/2021-01-20/FOREIGN")
        self.assertEqual(answer["status"], "STOP")

    def test_improper_capped_submission_refuses_exact_key(self):
        row = find(self.tables["before.csv"], model="B", security_id="X01")
        row["order"] += 1
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual((answer["status"], answer["issues"][0]["key"]), ("STOP", "before/B/2021-01-20/X01/order"))

    def test_before_absence_requires_confirmed_inventory(self):
        self.tables["positions.csv"].append(dict(model="H", date="2021-01-20", security_id="EXIT", shares=1, cents=500))
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual((answer["status"], answer["issues"][0]["key"]), ("STOP", "positions/H/2021-01-20/EXIT"))
        self.assertEqual(find(answer["pairs"], pair="H-M")["before_status"], "STOP")
        self.assertIsNone(find(answer["pairs"], pair="H-M")["distance_held_bp"])

    def test_mandatory_exit_cannot_be_inferred_from_ambiguous_zero_goals(self):
        rows = {f"X{n:02d}": dict(held=0, goal=0) for n in range(1, 16)}
        rows.update(A=dict(held=2, goal=0), B=dict(held=3, goal=0))
        own = dict(securities=rows)
        with self.assertRaises(Defect) as context:
            classify_exits([own], "2021-01-20")
        self.assertEqual(context.exception.issue["status"], "UNKNOWN")
        self.assertIsNone(rows["A"]["required_exit"])
        self.assertFalse(rows["X01"]["required_exit"])

    def test_does_not_depend_on_four_dates_or_market_directory(self):
        self.tables = artificial(5)
        self.write()
        answer = analyze(self.root, self.root)
        self.assertEqual(answer["status"], "OK")
        self.assertEqual((len(answer["rows"]), len(answer["pairs"]), len(answer["security_rows"])), (15, 15, 245))


class PublishedTests(unittest.TestCase):
    def test_all_keys_complete_with_exact_cash_and_exit_classification(self):
        answer = analyze(ROOT / "research/hq_reviews/r65/analysis", ROOT / "research/hq_reviews/r63/fixed")
        self.assertEqual((answer["status"], len(answer["rows"]), len(answer["security_rows"])), ("OK", 12, 224))
        self.assertEqual(len(answer["pair_security_rows"]), 232)
        self.assertEqual(sum(row["cash_cut_keys"] for row in answer["rows"]), 48)
        self.assertEqual(sum(row["limit_refusals"] for row in answer["rows"]), 20)
        self.assertEqual(sum(row["exits_known"] for row in answer["rows"]), 32)
        self.assertEqual(sum(row["exits_refused"] for row in answer["rows"]), 0)
        for row in answer["rows"]:
            self.assertLessEqual(row["reserve_micro"], row["cash_micro"])
        for row in answer["pairs"]:
            for stage in ("held", "goal", "order", "fill"):
                self.assertGreaterEqual(F(row[f"distance_{stage}_bp"]), abs(F(row[f"stock_gap_{stage}_bp"])))

    def test_inheritance_changes_with_measuring_target_or_executed_step(self):
        answer = analyze(ROOT / "research/hq_reviews/r65/analysis", ROOT / "research/hq_reviews/r63/fixed")
        common = find(answer["pairs"], pair="B-M", signal="2019-12-31")
        self.assertEqual(F(common["distance_held_bp"]), 0)
        self.assertIsNone(common["composition_distance_held_bp"])
        january = find(answer["pairs"], pair="B-M", signal="2020-01-31")
        february = find(answer["pairs"], pair="B-M", signal="2020-02-28")
        self.assertEqual([january.get(f"inherited_gt_{stage}") for stage in ("target", "submitted", "executed")],
                         [False, True, True])
        self.assertEqual([february.get(f"inherited_gt_{stage}") for stage in ("target", "submitted", "executed")],
                         [False, False, True])


if __name__ == "__main__":
    unittest.main()
