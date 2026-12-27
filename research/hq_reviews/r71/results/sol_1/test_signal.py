import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import process
from examples import lot_bounds, lot_cases, request, signal_cases
from run import LAYOUT_COUNTS, ROOT_PATH, SCALE_COLUMNS, Issue, calculate, read_csv, signal_layout, write


ROOT = ROLE.parents[4]


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.mark = {"TEST_A": 100, "TEST_B": 200, "TEST_Z": 80, "TEST_X": 50, "UNUSED": None}
        self.query = request(0, "2030-01-02", "3/2", {"TEST_X": 1, "TEST_B": 2, "TEST_Z": 1}, self.mark)

    def test_exact_value_order_and_json(self):
        before = copy.deepcopy(self.query)
        out = process(self.query)
        self.assertEqual(out, dict(
            status="OK", active=["TEST_B", "TEST_A"], exits=["TEST_X", "TEST_Z"],
            marks_cents={"TEST_B": 200, "TEST_A": 100, "TEST_X": 50, "TEST_Z": 80}, stock_micro=5_300_000,
        ))
        self.assertEqual(self.query, before)
        self.assertEqual(json.loads(json.dumps(out)), out)
        ranks = {"TEST_B": [2, -3], "TEST_A": [7, 0]}
        self.assertEqual([ranks[sid] for sid in out["active"]], [[2, -3], [7, 0]])
        self.assertEqual(out, process(dict(self.query, scale="17/3", regime=2)))

    def test_future_and_unneeded_values_cannot_change_result(self):
        future_low = dict(self.query, future_marks_cents={"TEST_B": 1})
        future_high = dict(self.query, future_marks_cents={"TEST_B": 60_000},
                           marks_cents={**self.mark, "UNUSED": {"future": "UNKNOWN"}})
        self.assertEqual(process(future_low), process(future_high))
        self.assertEqual(process(future_low)["stock_micro"], 5_300_000)

    def test_matches_absolute_import_without_data_reads(self):
        spec = importlib.util.spec_from_file_location("r71_sol1_integration", ROLE / "adapter.py")
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch("builtins.open", side_effect=AssertionError("data read")), patch("io.open", side_effect=AssertionError("data read")):
            spec.loader.exec_module(module)
            self.assertEqual(module.process(self.query), process(self.query))

    def test_unknown_for_required_missing_prices_only(self):
        for sid in ("TEST_A", "TEST_X"):
            for replaced in (False, True):
                with self.subTest(sid=sid, replaced=replaced):
                    marks = self.mark.copy()
                    if replaced:
                        marks[sid] = None
                    else:
                        marks.pop(sid)
                    result = process(dict(self.query, marks_cents=marks))
                    self.assertEqual(result["status"], "UNKNOWN")
                    self.assertEqual(result["missing_ids"], [sid])
                    self.assertTrue(result["reason"])
                    self.assertNotIn("stock_micro", result)

    def test_invalid_shapes_and_nonpositive_values_stop(self):
        variations = (
            {"op": "risk"}, {"regime": True}, {"regime": "0"}, {"regime": 3},
            {"model": "TEST"}, {"signal": "2030-02-31"}, {"signal": "20300102"},
            {"ids": []}, {"ids": ["TEST_A"] * 2}, {"ids": [str(i) for i in range(17)]},
            {"held": {"TEST_A": 0}}, {"held": {"TEST_A": True}}, {"held": {"TEST_A": -1}},
            {"marks_cents": None}, *({"marks_cents": dict(self.mark, TEST_A=v)} for v in (0, -2, True, "100")),
            *({"scale": v} for v in ("0", "1/0", "-1", "NaN", "1.5", 2)),
        )
        for change in variations:
            with self.subTest(change=change):
                out = process(dict(self.query, **change))
                self.assertEqual(out["status"], "STOP")
                self.assertTrue(out["reason"])

    def test_refused_exit_and_reentry(self):
        cases = signal_cases()
        self.assertEqual(cases["exit_refused"]["response"]["exits"], ["TEST_X"])
        self.assertEqual(cases["exit_already_filled"]["response"]["exits"], [])
        self.assertEqual(cases["missing_exit_mark"]["response"]["status"], "UNKNOWN")
        returned = process(dict(cases["exit_refused"]["request"], ids=["TEST_X", "TEST_B"]))
        self.assertEqual(returned["active"], ["TEST_X", "TEST_B"])
        self.assertEqual(returned["exits"], [])

    def test_monotonic_marks_independent_held_states(self):
        cases = signal_cases()
        self.assertEqual([cases[f"rising_{i}"]["response"]["stock_micro"] for i in (1, 2, 3)],
                         [8_000_000, 4_800_000, 7_500_000])
        self.assertEqual([cases[f"falling_{i}"]["response"]["stock_micro"] for i in (1, 2, 3)],
                         [6_500_000, 1_600_000, 0])
        self.assertEqual(cases["rounded_to_zero"]["response"]["status"], "STOP")


class LotTests(unittest.TestCase):
    def test_hard_endpoints_for_both_coordinates(self):
        w = Fraction(1, 2)
        result = lot_bounds(w, 200_000, 5)
        self.assertEqual(result["lot"], 2)
        self.assertEqual((result["capital_min_micro"], result["capital_max_micro"]), (200_000, 299_999))
        self.assertEqual((result["price_min_cents"], result["price_max_cents"]), (4, 5))
        self.assertEqual([lot_bounds(w, v, 5)["lot"] for v in (199_999, 200_000, 299_999, 300_000)], [1, 2, 2, 3])
        self.assertEqual([lot_bounds(w, 200_000, p)["lot"] for p in (3, 4, 5, 6)], [3, 2, 2, 1])

    def test_zero_lot_uses_only_open_lower_price_bound(self):
        result = lot_bounds(Fraction(3, 5), 50_000, 4)
        self.assertEqual(result["lot"], 0)
        self.assertEqual(result["price_min_cents"], 4)
        self.assertIsNone(result["price_max_cents"])
        self.assertEqual(result["capital_max_micro"], 66_666)
        self.assertEqual(lot_bounds(Fraction(3, 5), 50_000, 3)["lot"], 1)

    def test_common_scale_cash_and_rounding(self):
        rows = {r["case"]: r for r in lot_cases()}
        self.assertEqual([rows[k]["lot"] for k in ("cash_base", "cash_up", "cash_down")], [7, 5, 12])
        self.assertEqual(rows["rounding_base"]["quota_shares"], rows["common_scale"]["quota_shares"])
        rounded = rows["rounding_break"]
        self.assertEqual((rounded["unrounded_lot"], rounded["lot"]), (2, 1))
        self.assertEqual((rounded["price_cents"], rounded["price_b_cents"]), (8, 4))


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt, cls.tables, cls.examples = calculate(ROOT)
        cls.layout = {
            name: read_csv(ROOT, ROOT_PATH / "layout" / f"{name}.csv", count)
            for name, count in LAYOUT_COUNTS.items()
        }
        cls.scales = read_csv(ROOT, ROOT_PATH / "factors/scale.csv", 759, SCALE_COLUMNS)

    def test_key_coverage_scope_and_mark_dependency(self):
        r = self.receipt
        self.assertEqual((r["dates"], r["transitions"], r["signals"], r["passport_rows"]), (253, 252, 12, 36))
        self.assertEqual((r["active_keys"], r["mark_keys"], r["first_entries"], r["reentries"], r["departures"], r["possible_exit_keys"]),
                         (192, 490, 55, 13, 52, 298))
        self.assertEqual(r["market_path_status"], "STOP")
        gaps = [row for row in self.tables["restrictions"] if row["missing_nominal_exit_ids_if_held"]]
        self.assertEqual([(row["signal"], row["missing_nominal_exit_ids_if_held"]) for row in gaps],
                         [("2020-11-30", "CUSIP.717081103")])
        self.assertTrue(all(not row["missing_nominal_active_ids"] for row in self.tables["restrictions"]))
        self.assertTrue(all(row["strict_active_unavailable_count"] == 16 for row in self.tables["restrictions"]))

    def test_rank_and_scale_grid_are_checked(self):
        reversed_layout = {name: list(reversed(rows)) for name, rows in self.layout.items()}
        manifests, _, _ = signal_layout(reversed_layout, list(reversed(self.scales)))
        self.assertEqual(manifests, self.tables["signals"])
        changed = copy.deepcopy(self.layout)
        for name in ("marks", "universe"):
            changed[name][1]["ordinal"] = changed[name][0]["ordinal"]
        with self.assertRaisesRegex(Issue, "порядок"):
            signal_layout(changed, self.scales)
        broken = copy.deepcopy(self.scales)
        broken[1]["next_close"] = "0"
        with self.assertRaisesRegex(Issue, "флаги"):
            signal_layout(self.layout, broken)

    def test_no_prices_or_state_in_real_key_passports(self):
        forbidden = {"held", "marks_cents", "stock_micro", "cash_micro"}
        self.assertTrue(all(not forbidden.intersection(row) for row in self.tables["signals"]))
        for row in self.tables["signals"]:
            raw = [item for item in self.layout["universe"] if item["signal"] == row["signal"] and item["active"] == "1"]
            expected = [item["security_id"] for item in sorted(raw, key=lambda item: int(item["ordinal"]))]
            self.assertEqual(row["active_ids_in_matrix_order"].split(), expected)


class CustodyTests(unittest.TestCase):
    def test_missing_and_changed_hash_are_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, tables, examples = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            write(root / "out", receipt, tables, examples)
            self.assertEqual(json.loads((root / "out/receipt.json").read_text())["status"], "UNKNOWN")
            missing = root / receipt["issues"][0]["key"]
            missing.parent.mkdir(parents=True)
            missing.write_text("changed\n")
            receipt, _, _ = calculate(root)
            self.assertEqual(receipt["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
