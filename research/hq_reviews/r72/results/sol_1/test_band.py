import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import band_of, process
from run import Issue, calculate, quote_index, snapshot, write
from study import bands, decompose


ROOT = ROLE.parents[4]


class AdapterTests(unittest.TestCase):
    def test_inclusive_edges_and_exact_signed_buffers(self):
        examples = (
            (19, "-500", "0", "1000", "INSIDE"), (21, "500", "1000", "0", "INSIDE"),
            (18, "-1000", "-500", "1500", "BELOW"), (22, "1000", "1500", "-500", "ABOVE"),
        )
        for last, change, lower, upper, band in examples:
            with self.subTest(last=last):
                self.assertEqual(process(dict(op="band", first=20, last=last)),
                                 dict(status="OK", change_bp=change, lower_bp=lower, upper_bp=upper, band=band))
        self.assertEqual(process(dict(op="band", first=3, last=4))["change_bp"], "10000/3")

    def test_unknown_and_malformed_requests_are_distinct(self):
        for request in (dict(op="band", first=None, last=20), dict(op="band", first=20, last=None)):
            self.assertEqual(process(request)["status"], "UNKNOWN")
        for bad in (True, False, 0, -1, 2.0, "20"):
            self.assertEqual(process(dict(op="band", first=bad, last=20))["status"], "STOP")
            self.assertEqual(process(dict(op="band", first=None, last=bad))["status"], "STOP")
        self.assertEqual(process(dict(op="band", first=20))["status"], "STOP")
        self.assertEqual(process(dict(op="pick", first=20, last=19))["status"], "STOP")

    def test_pure_absolute_import_and_exact_json(self):
        spec = importlib.util.spec_from_file_location("r72_sol1_integration", ROLE / "adapter.py")
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        query = dict(op="band", first=20, last=21, future=999)
        before = copy.deepcopy(query)
        with patch("builtins.open", side_effect=AssertionError("data read")), patch("io.open", side_effect=AssertionError("data read")):
            spec.loader.exec_module(module)
            out = module.process(query)
        self.assertEqual(query, before)
        self.assertEqual(out, json.loads(json.dumps(out)))
        self.assertEqual(out, process(dict(query, future=1)))


class ArithmeticTests(unittest.TestCase):
    def test_effects_multiply_and_add_without_rounding_residual_loss(self):
        row = decompose(3, 3, 4, 5, F(3, 2), F(151, 100))
        self.assertEqual(row["source_multiplier"] * row["scale_ratio"] * row["rounding_multiplier"], row["observed_multiplier"])
        self.assertEqual(row["source_bp"] + row["scale_effect_bp"] + row["rounding_effect_bp"], row["change_bp"])
        self.assertEqual((row["source_band"], row["continuous_band"], row["band"]), ("INSIDE", "INSIDE", "ABOVE"))
        self.assertTrue(row["rounding_only_change"])

    def test_rounding_can_cancel_and_different_scales_can_flip_sides(self):
        row = decompose(20, 21, 20, 21, F(1), F(1051, 1050))
        self.assertEqual((row["scale_transition"], row["rounding_transition"]), ("OUT", "IN"))
        self.assertTrue(row["rounding_cancels_scale"])
        self.assertFalse(row["rounding_only_change"])
        row = decompose(100, 94, 100, 113, F(1), F(6, 5))
        self.assertEqual((row["source_band"], row["band"], row["scale_boundaries"]), ("BELOW", "ABOVE", 2))
        self.assertEqual(row["scale_transition"], "OPPOSITE_SIDE")
        self.assertEqual((row["source_direction"], row["direction"]), (-1, 1))

    def test_scale_interval_includes_both_endpoints(self):
        row = decompose(100, 94, 100, 94, F(1), F(1))
        lo, hi = row["continuous_scale_min"], row["continuous_scale_max"]
        gross = row["source_multiplier"]
        self.assertEqual((lo, hi), (F(95, 94), F(105, 94)))
        checks = [band_of(10_000 * (gross*k - 1)) for k in (lo-F(1, 1000), lo, hi, hi+F(1, 1000))]
        self.assertEqual(checks, ["BELOW", "INSIDE", "INSIDE", "ABOVE"])

    def test_weighting_is_by_pairs_or_by_nonempty_signals(self):
        basis = [("one", 110), ("two", 100), ("two", 100), ("two", 100)]
        rows = [dict(signal=s, regime="source", activity="ACTIVE", status="OK",
                     **decompose(100, p, 100, p, F(1), F(1))) for s, p in basis]
        result = bands(rows, ["one", "two"])
        annual = next(r for r in result if (r["scope"], r["regime"], r["activity"]) == ("ALL_WINDOWS", "source", "ALL"))
        self.assertEqual(annual["outside_key_fraction"], F(1, 4))
        self.assertEqual(annual["outside_equal_signal_fraction"], F(1, 2))
        empty = next(r for r in result if (r["scope"], r["regime"], r["activity"]) == ("ALL_WINDOWS", "source", "INACTIVE"))
        self.assertIsNone(empty["outside_equal_signal_fraction"])
        self.assertEqual(empty["signals_in_rate"], 0)


class InputTests(unittest.TestCase):
    def test_unknown_cannot_smuggle_a_price(self):
        signal, execution = "2020-01-31", "2020-02-03"
        keys = {(signal, "TEST"): (execution, False)}
        admitted = {(signal, "TEST"): False}
        row = dict(phase="signal", signal=signal, date=signal, security_id="TEST", status="UNKNOWN",
                   source_cents="", m0_cents="", m1_cents="", m2_cents="")
        self.assertIsNone(quote_index([row], keys, admitted, {})["signal", signal, "TEST"]["source"])
        with self.assertRaisesRegex(Issue, "UNKNOWN"):
            quote_index([dict(row, source_cents="200")], keys, admitted, {})

    def test_cutoff_hides_unreadable_future_row_before_quote_checks(self):
        signal, execution = "2020-01-31", "2020-02-03"
        keys = {(signal, "TEST"): (execution, True)}
        admitted = {(signal, "TEST"): True}
        scales = {(mode, signal): F(1) for mode in ("0", "1", "2")}
        first = dict(phase="signal", signal=signal, date=signal, security_id="TEST", status="OK",
                     source_cents="200", m0_cents="200", m1_cents="200", m2_cents="200")
        poison = dict(phase="execution", date=execution)
        self.assertEqual(snapshot([first], keys, admitted, scales, signal),
                         snapshot([first, poison], keys, admitted, scales, signal))
        with self.assertRaises(Issue):
            snapshot([first, poison], keys, admitted, scales, execution)


class LockedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt, cls.output = calculate(ROOT)

    def test_all_windows_use_same_keys_and_keep_unknown(self):
        r = self.receipt
        self.assertEqual((r["status"], r["signals"], r["expected_pairs"], r["common_pairs"]), ("OK", 12, 490, 489))
        self.assertEqual(r["unknown_keys"], [dict(signal="2020-11-30", security_id="CUSIP.717081103", phases="signal execution")])
        pairs = self.output["pairs"]
        for mode in ("source", "0", "1", "2"):
            selected = [row for row in pairs if row["regime"] == mode]
            self.assertEqual(len(selected), 490)
            self.assertEqual(sum(row["status"] == "OK" for row in selected), 489)
            self.assertTrue(all("change_bp" not in row for row in selected if row["status"] != "OK"))
        self.assertEqual(len(self.output["bands"]), 156)

    def test_measured_crossings_and_nearest_buffer(self):
        full = [row for row in self.output["bands"] if row["scope"] == "ALL_WINDOWS" and row["activity"] == "ALL"]
        self.assertEqual([row["outside"] for row in full], [34, 44, 56, 10])
        self.assertEqual([row["scale_changed_keys"] for row in full], [0, 73, 82, 32])
        self.assertEqual([row["rounding_changed_keys"] for row in full], [0, 1, 0, 0])
        self.assertEqual([row["rounding_only_changes"] for row in full], [0, 0, 0, 0])
        nearest = min((row for row in self.output["frontiers"] if row["series"] == "ROUNDED"), key=lambda row: row["distance_bp"])
        self.assertEqual((nearest["regime"], nearest["signal"], nearest["security_id"]), ("0", "2020-08-31", "CUSIP.00206R102"))
        self.assertEqual(nearest["signed_buffer_bp"], F(250, 303))
        self.assertLess(nearest["scale_ratio"], nearest["continuous_scale_min"])

    def test_prefixes_first_two_signals_are_exact(self):
        rows = self.output["causality"]
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r["agrees_with_reference"] and r["unchanged_after_tail_replacement"] for r in rows))
        self.assertTrue(all(r["unknown"] == r["keys"] for r in rows if r["phase"] == "signal"))
        self.assertTrue(all(r["comparable"] == r["keys"] for r in rows if r["phase"] == "execution"))


class CustodyTests(unittest.TestCase):
    def test_missing_and_changed_hash_are_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, output = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            write(root / "out", receipt, output)
            self.assertEqual(json.loads((root / "out/receipt.json").read_text())["status"], "UNKNOWN")
            path = root / receipt["issues"][0]["key"]
            path.parent.mkdir(parents=True)
            path.write_text("changed\n")
            receipt, _ = calculate(root)
            self.assertEqual(receipt["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
