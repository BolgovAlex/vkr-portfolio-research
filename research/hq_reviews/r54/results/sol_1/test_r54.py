"""Проверки стыка модуля, открытых выходов и точных границ"""

from copy import deepcopy
import csv
from fractions import Fraction
import inspect
import json
from pathlib import Path
import runpy
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r54.results.sol_1.bounds import Affine
from research.hq_reviews.r54.results.sol_1.bridge import MODELS, Packet, executed, positions
from research.hq_reviews.r54.results.sol_1.inputs import METHODS, R54, load
from research.hq_reviews.r54.results.sol_1.run import write_outputs
from research.hq_reviews.r54.results.sol_1.study import calculate, snapshot


def exhaustive(nav0, equity0, base_values, changes):
    values = dict(base_values)
    for row in changes:
        values.setdefault(row["security_id"], 0)
    selected = []
    low, high, violations = {}, {}, {}

    def walk(i, nav, equity):
        if i == len(changes):
            scores = {"80": 4 * nav - 5 * equity, "10": nav - 10 * max(values.values())}
            mask = sum(selected)
            for name, score in scores.items():
                lo, hi = low.get(name), high.get(name)
                rank = (len(selected), tuple(selected))
                if lo is None or (score, rank) < (lo[0], lo[1]):
                    low[name] = score, rank, mask
                if hi is None or (-score, rank) < (-hi[0], hi[1]):
                    high[name] = score, rank, mask
                if score < 0 and (name not in violations or rank < violations[name][0]):
                    violations[name] = rank, mask
            return
        walk(i + 1, nav, equity)
        row = changes[i]
        sid = row["security_id"]
        effect = row["equity_delta_micro"]
        selected.append(1 << (row["tick"] - 1))
        values[sid] += effect
        walk(i + 1, nav + row["nav_delta_micro"], equity + effect)
        values[sid] -= effect
        selected.pop()

    walk(0, nav0, equity0)
    return low, high, violations


class BoundaryTests(unittest.TestCase):
    def test_limit_is_inclusive_for_both_sides(self):
        buy = Packet(0, 3, 100, False)
        sell = Packet(3, -3, 100, True)
        self.assertEqual([executed(buy, p) for p in (99, 100, 101)], [3, 3, 0])
        self.assertEqual([executed(sell, p) for p in (99, 100, 101)], [0, -3, -3])

    def test_lexicographic_violation_and_touch(self):
        self.assertEqual(Affine(4, (-3, -5, -9)).first_negative(), (1,))
        self.assertIsNone(Affine(5, (-2, -3)).first_negative())
        self.assertEqual(Affine(-1, (4,)).first_negative(), ())


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = ROOT / R54
        cls.editions, cls.books, cls.money = load(cls.folder)
        cls.base = {edit.sid: edit.initial for edit in cls.editions}
        cls.tables = calculate(cls.folder, cls.editions, cls.books, cls.money)
        with (cls.folder / "packets.csv").open(encoding="utf-8", newline="") as stream:
            cls.packet_rows = list(csv.DictReader(stream))

    def write_packet_fixture(self, folder, rows):
        for name in ("universe.csv", "cash.csv"):
            copyfile(self.folder / name, folder / name)
        with (folder / "packets.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(self.packet_rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def test_bridge_is_autonomous_and_marks_leave_trades_frozen(self):
        module = runpy.run_path(str(HERE / "bridge.py"))
        evaluate = module["positions"]
        self.assertEqual(tuple(inspect.signature(evaluate).parameters), ("folder", "model", "trade_prices", "marks"))
        edit = next(e for e in self.editions if e.sid == "CUSIP.760759100")
        trade = dict(self.base)
        marks = trade | {edit.sid: edit.corrected}
        before = deepcopy((trade, marks))
        initial = evaluate(self.folder, "B", trade, trade)
        after = evaluate(self.folder, "B", trade, marks)
        self.assertEqual((trade, marks), before)
        self.assertEqual(set(initial), {"holdings", "buy_micro", "sales_micro", "fees_micro", "equity_micro",
                                        "fills", "failed_exits"})
        self.assertEqual(after | {"equity_micro": initial["equity_micro"]}, initial)
        self.assertNotEqual(after["equity_micro"], initial["equity_micro"])
        self.assertEqual(after["holdings"]["CUSIP.94106L109"], 0)

    def test_invalid_inputs_and_bad_keys_are_value_errors(self):
        for invalid in (
            {name: cents for name, cents in self.base.items() if name != "CUSIP.760759100"},
            self.base | {"CUSIP.760759100": True},
        ):
            with self.assertRaisesRegex(ValueError, "marks"):
                positions(self.folder, "B", self.base, invalid)
        with self.assertRaisesRegex(ValueError, "неподдерживаемая книга"):
            positions(self.folder, "X", self.base, self.base)
        with TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, "universe.csv"):
                positions(Path(work), "H", self.base, self.base)

    def test_missing_unchanged_holding_is_rejected(self):
        target = next(row for row in self.packet_rows
                      if (row["model"], row["security_id"]) == ("H", "CUSIP.478160104"))
        self.assertEqual((target["held"], target["change"]), ("19", "0"))
        with TemporaryDirectory() as work:
            folder = Path(work)
            self.write_packet_fixture(folder, [row for row in self.packet_rows if row != target])
            with self.assertRaisesRegex(ValueError, r"packets\.csv.*H,CUSIP\.478160104"):
                positions(folder, "H", self.base, self.base)

    def test_replacing_packet_key_at_same_row_count_is_rejected_for_all_books(self):
        rows = [dict(row, security_id="CUSIP.025537101", held="0")
                if (row["model"], row["security_id"]) == ("H", "CUSIP.478160104") else row
                for row in self.packet_rows]
        self.assertEqual(len(rows), len(self.packet_rows))
        with TemporaryDirectory() as work:
            folder = Path(work)
            self.write_packet_fixture(folder, rows)
            diagnostic = r"packets\.csv.*H,CUSIP\.478160104.*H,CUSIP\.025537101"
            for model in MODELS:
                with self.subTest(model=model), self.assertRaisesRegex(ValueError, diagnostic):
                    positions(folder, model, self.base, self.base)

    def test_reordering_complete_packet_preserves_positions(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            self.write_packet_fixture(folder, reversed(self.packet_rows))
            for model in MODELS:
                with self.subTest(model=model):
                    self.assertEqual(positions(folder, model, self.base, self.base),
                                     positions(self.folder, model, self.base, self.base))

    def test_counts_cash_and_policy_parity(self):
        all_edits = {edit.sid: edit.corrected for edit in self.editions}
        expected = {"H": (13, 4), "B": (14, 3), "M": (14, 4)}
        for model in MODELS:
            locked = snapshot(self.folder, model, "LOCKED", self.base, all_edits, self.money[model])
            restated = snapshot(self.folder, model, "RESTATED", self.base, all_edits, self.money[model])
            kept = snapshot(self.folder, model, "RESTATED", self.base, all_edits, self.money[model], "KEEP")
            self.assertEqual((locked.deal["fills"], locked.deal["failed_exits"]), (expected[model][0], 0))
            self.assertEqual((restated.deal["fills"], restated.deal["failed_exits"]), (0, expected[model][1]))
            self.assertEqual((restated.deal["buy_micro"], restated.deal["sales_micro"], restated.deal["fees_micro"]),
                             (0, 0, 0))
            self.assertEqual(restated.nav, kept.nav)
            fe = self.money[model].fe
            self.assertEqual(restated.closing_cash - kept.closing_cash, fe)
            self.assertEqual(kept.closing_rights - restated.closing_rights, fe)

    def test_status_changes_are_separate_from_nav(self):
        rows = {(row["model"], row["method"], row["tick"]): row for row in self.tables["exposure.csv"]}
        self.assertEqual(len(rows), 120)
        self.assertFalse(any(row["violation80"] for row in rows.values()))
        for method in METHODS:
            early, late = rows["B", method, 14], rows["B", method, 15]
            self.assertFalse(early["violation10"])
            self.assertTrue(late["violation10"])
            self.assertGreater(late["nav_micro"], early["nav_micro"])
            self.assertEqual(late["slack10_issue"], "CUSIP.760759100")
        for model in ("H", "M"):
            row = rows[model, "RESTATED", 19]
            self.assertEqual(row["failed_exits"], 4)
            self.assertFalse(row["violation80"] or row["violation10"])

    def test_affine_extrema_and_first_violations_against_exhaustive_masks(self):
        table = {(row["model"], row["method"], row["limit"]): row for row in self.tables["bounds.csv"]}
        for model in MODELS:
            base_state = snapshot(self.folder, model, "LOCKED", self.base, self.base, self.money[model])
            for method in METHODS:
                # Нулевой эффект цены не нужен ни одному свидетелю наименьшего размера
                moves = [row for row in self.tables["corrections.csv"]
                         if (row["model"], row["method"]) == (model, method)
                         and (row["nav_delta_micro"] or row["equity_delta_micro"])]
                low, high, violations = exhaustive(base_state.nav, base_state.deal["equity_micro"],
                                                  base_state.values, moves)
                for limit, scale in (("80", 5), ("10", 10)):
                    with self.subTest(model=model, method=method, limit=limit):
                        row = table[model, method, limit]
                        self.assertEqual((row["min_micro"], row["min_mask"]), (Fraction(low[limit][0], scale), low[limit][2]))
                        self.assertEqual((row["max_micro"], row["max_mask"]), (Fraction(high[limit][0], scale), high[limit][2]))
                        actual = violations.get(limit)
                        if actual:
                            self.assertEqual((row["min_corrections"], row["witness_mask"]), (actual[0][0], actual[1]))
                            self.assertLess(row["witness_slack_micro"], 0)
                        else:
                            self.assertIsNone(row["min_corrections"])
                            self.assertEqual((row["witness_mask"], row["witness_slack_micro"]),
                                             (row["min_mask"], row["min_micro"]))

    def test_artifact_bytes_and_operational_statuses(self):
        output = HERE / "output"
        receipt = json.loads((output / "receipt.json").read_bytes())
        self.assertEqual((receipt["strict"], receipt["submission"], receipt["real_execution"]),
                         ("STOP", "STOP", "UNKNOWN"))
        self.assertEqual(receipt["output_rows"], {name: len(rows) for name, rows in self.tables.items()})
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out"
            write_outputs(dest, self.tables, receipt)
            self.assertEqual({p.name for p in dest.iterdir()}, {p.name for p in output.iterdir()})
            for path in dest.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
