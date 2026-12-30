import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from api import seam
from basis import Basis, split_evidence
from run import BASE, calculation, write_result
from study import Differences


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


def quote(signal, old, date="2020-03-02", issue="1", failure="0", quote_status=None):
    return dict(
        signal=signal, issue=issue, date=date, old=old,
        quote=quote_status or ("OK" if old else "BASIS"), basis_failure=failure,
    )


class SeamTest(unittest.TestCase):
    def setUp(self):
        self.old = quote("2020-01-31", "9.00")
        self.new = quote("2020-02-28", "9.0100")
        self.patch = dict(date="2020-03-02", issue="1", main="9.008", cta_first="9.008")

    def test_orders_paths_and_computes_exact_delta_and_bp(self):
        result = seam([self.new, self.old], self.patch)
        self.assertEqual(result["old_path"], 9)
        self.assertEqual(result["new_path"], Fraction(901, 100))
        self.assertEqual(result["delta"], Fraction(1, 100))
        self.assertEqual(result["bp"], Fraction(100, 9))
        self.assertEqual(result["common"], Fraction(1126, 125))
        self.assertEqual(result["common"], result["cta_first"])

    def test_overlay_empty_main_is_literal(self):
        rows = [self.old, dict(self.new, old="9.0")]
        out = seam(rows, dict(self.patch, main=""))
        self.assertEqual(out["delta"], 0)
        self.assertIsNone(out["common"])
        self.assertEqual(out["cta_first"], Fraction(1126, 125))

    def test_only_one_known_original_mark_does_not_create_delta(self):
        out = seam([self.old, dict(self.new, old="")], None)
        self.assertIsNone(out["delta"])
        self.assertIsNone(out["bp"])
        self.assertEqual(out["common"], 9)
        self.assertEqual(out["cta_first"], 9)

    def test_two_disagreeing_prices_without_support_stay_unresolved(self):
        out = seam([self.old, self.new], None)
        self.assertEqual(out["delta"], Fraction(1, 100))
        self.assertIsNone(out["common"])
        self.assertIsNone(out["cta_first"])

    def test_invalid_key_or_price_raises(self):
        alterations = (
            ([self.old], None), ([self.old, self.old], None),
            ([self.old, dict(self.new, issue="2")], None), ([self.old, dict(self.new, date="2020-03-03")], None),
            ([self.old, dict(self.new, signal="2020-03-03")], None),
            ([self.old, dict(self.new, old="0")], None), ([dict(self.old, old="-30"), self.new], None),
            ([self.old, self.new], dict(self.patch, issue="2")), ([self.old, self.new], dict(self.patch, main="NaN")),
        )
        for rows, patch in alterations:
            with self.subTest(rows=rows, patch=patch), self.assertRaises(ValueError):
                seam(rows, patch)


class UnitTest(unittest.TestCase):
    def test_new_path_cannot_clear_earlier_break_of_same_holding(self):
        state = Basis()
        start = quote("2020-01-31", "", date="2020-02-28", failure="1")
        state.advance(1, 0, [start], (), "NO_RECORDED_SPLIT")
        old, new = quote("2020-01-31", "9.00"), quote("2020-02-28", "9")
        own, carried = state.advance(1, 1, [old, new], (), "NO_RECORDED_SPLIT")
        self.assertEqual(own, ("2020-02-28", "BASIS_FAILURE"))
        self.assertEqual(carried, own)
        self.assertEqual(seam([old, new], None)["common"], 9)
        new = dict(new, date="2020-03-03")
        self.assertEqual(state.advance(1, 2, [new], (), "NO_RECORDED_SPLIT"), (None, own))

    def test_missing_session_within_old_path_breaks_unit(self):
        state = Basis()
        initial = quote("2020-01-31", "10.5")
        state.advance(1, 0, [initial], (), "NO_RECORDED_SPLIT")
        later = dict(initial, date="2020-03-04")
        local, carry = state.advance(1, 2, [later], (), "NO_RECORDED_SPLIT")
        self.assertEqual(local, ("2020-03-04", "MISSING_SESSION"))
        self.assertEqual(carry, local)

    def test_documented_split_evidence_once_and_disagreement(self):
        record = dict(kind="splits", status="quantity_split_with_document", factor="2", basis_failure="0")
        self.assertEqual(split_evidence([record, dict(record)]), ("DOCUMENTED", Fraction(2)))
        self.assertEqual(split_evidence([record, dict(record, factor="3")]), ("UNKNOWN", None))
        self.assertEqual(split_evidence([record, dict(record, basis_failure="1")]), ("UNKNOWN", None))


class ThresholdTest(unittest.TestCase):
    def test_cutoffs_are_strict_and_on_positive_old_denominator(self):
        engine = Differences()
        engine.observe(dict(
            date="2020-03-02", issue=1, old_signal="2020-01-31", new_signal="2020-02-28", price_reason="PATH",
            old_path=Fraction(10), new_path=Fraction(1001, 100), delta=Fraction(1, 100), bp=Fraction(10),
            common=None, cta_first=None, main_vs_old_usd=None, main_vs_old_bp=None,
            cta_first_vs_old_usd=None, cta_first_vs_old_bp=None,
        ))
        _, stats = engine.result(1)
        self.assertEqual((stats["paths"]["above_cent"], stats["paths"]["above_1bp"], stats["paths"]["above_10bp"]), (0, 1, 0))
        self.assertEqual(stats["main_vs_old"]["unknown"], 1)


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculation(ROOT)

    def test_price_resolution_and_lost_comparisons(self):
        self.assertEqual(self.receipt["panel"]["shared"], 30769)
        self.assertEqual(self.receipt["original"], {"EQUAL": 30593, "DIFFERENT": 158, "BOTH_MISSING": 18})
        self.assertEqual(len(self.tables[0]), 210)
        main, cta = (self.receipt["price_modes"][key] for key in ("main", "cta_first"))
        self.assertEqual(main["share_differences_resolved"], Fraction(13, 158))
        self.assertEqual(main["share_original_comparisons_lost"], Fraction(179, 30751))
        self.assertEqual(cta["share_original_comparisons_lost"], Fraction(145, 30751))
        self.assertEqual((main["missing_mark"], main["transfer_unknown"], cta["transfer_unknown"]), (193, 197, 163))

    def test_disagreeing_thresholds_and_actual_maxima(self):
        stats = self.receipt["comparisons"]["paths"]
        counts = {(r["gt_cent"], r["gt_1bp"], r["gt_10bp"]): r["keys"] for r in stats["bins"]}
        self.assertEqual(counts, {(False, False, False): 7, (False, True, False): 128,
                                  (True, False, False): 5, (True, True, False): 18})
        self.assertEqual(stats["maxima"]["delta_usd"]["delta_usd"], Fraction(-1, 10))
        self.assertEqual(stats["maxima"]["bp"]["bp"], Fraction(2000, 421))

    def test_corporate_cases_keep_quantity_and_dividend_separate(self):
        self.assertEqual(len(self.tables[2]), 287)
        self.assertEqual(self.receipt["corporate_cases"], {
            "dividend_RATE_RECORDED": 261, "dividend_RATE_UNKNOWN": 5, "split_DOCUMENTED": 3, "split_UNKNOWN": 18,
        })
        cases = self.receipt["examples"]
        blocked = cases["price_known_unit_unknown"]
        self.assertEqual(blocked["common"], Fraction(2241, 50))
        self.assertIsNone(blocked["delta"])
        self.assertEqual(blocked["main_transfer"], "UNKNOWN")
        self.assertEqual(cases["documented_split"]["split_rows"], 2)
        self.assertEqual(cases["documented_split"]["split_factor"], 2)
        self.assertFalse(cases["recorded_dividend"]["new_purchase_dividend_eligible"])


class PublicationTest(unittest.TestCase):
    def test_api_import_by_path(self):
        before = sys.path[:]
        spec = importlib.util.spec_from_file_location("r116_sol1_api", HERE / "api.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(sys.path, before)
        self.assertTrue(callable(module.seam))

    def test_stop_and_unknown_are_persisted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            self.assertEqual(write_result(root, output), "UNKNOWN")
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("bad\n", encoding="utf-8")
            self.assertEqual(write_result(root, output), "STOP")
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["scope"]["broad_market_link"], "UNKNOWN")
            self.assertFalse((output / "seams.csv").exists())


if __name__ == "__main__":
    unittest.main()
