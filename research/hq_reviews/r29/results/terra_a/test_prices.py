"""Проверки независимой сборки и точных искусственных поправок"""

import csv
import io
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import prices


def mark(**changes):
    row = dict(signal="2020-05-29", security_id="CUSIP.SYNTH", active="1",
               signal_at_utc="2020-05-29T23:00:00+00:00", next_session="2020-06-01",
               mark_usd="10.005", admission="CONDITIONAL", nominal_mark_admitted="1",
               mark_status="conditional_nominal_close")
    row.update(changes)
    return row


def close(**changes):
    row = dict(signal="2020-05-29", date="2020-06-12", security_id="CUSIP.SYNTH",
               source_rows="1", source_status="conditional_nominal_vendor_close", source_close_usd="100.005",
               share_factor_from_anchor="1.0", cash_failure="false", basis_failure="false", unit="USD",
               admissible="OK", admissible_close_usd="100.005", reason="")
    row.update(changes)
    return row


class SyntheticTests(unittest.TestCase):
    def test_exact_nonzero_factor_without_rounding_or_mutation(self):
        source = close()
        adjusted = prices.synthetic_transform(source, kind="closes", bps=1, origin="SYNTHETIC")
        expected = Fraction("100.005") * (Fraction(1) + Fraction(1, 10000))
        self.assertEqual(Fraction(adjusted["source_close_usd"]), expected)
        self.assertEqual(Fraction(adjusted["admissible_close_usd"]), expected)
        self.assertNotEqual(expected * 100, int(expected * 100))
        self.assertEqual((adjusted["admissible"], adjusted["reason"], source["source_close_usd"]), ("OK", "", "100.005"))
        adjusted_mark = prices.synthetic_transform(mark(), kind="marks", bps=25, origin="SYNTHETIC")
        self.assertEqual(Fraction(adjusted_mark["mark_usd"]), Fraction("10.005") * Fraction(10025, 10000))
        self.assertEqual(adjusted_mark["nominal_mark_admitted"], "1")

    def test_unknown_cash_candidate_is_adjusted_but_not_admitted(self):
        candidate = close(source_close_usd="28.61", admissible_close_usd="", admissible="UNKNOWN",
                          cash_failure="true", reason="CASH_FAILURE")
        adjusted = prices.synthetic_transform(candidate, kind="closes", bps=1, origin="SYNTHETIC")
        self.assertEqual(Fraction(adjusted["source_close_usd"]), Fraction("28.61") * Fraction(10001, 10000))
        self.assertEqual((adjusted["admissible"], adjusted["admissible_close_usd"], adjusted["reason"]),
                         ("UNKNOWN", "", "CASH_FAILURE"))

    def test_missing_and_basis_are_not_filled(self):
        missing = close(source_rows="0", source_status="", source_close_usd="", share_factor_from_anchor="",
                        cash_failure="", basis_failure="", admissible="UNKNOWN", admissible_close_usd="", reason="SOURCE_MISSING")
        basis = close(source_status="unresolved_price_basis", source_close_usd="", cash_failure="false", basis_failure="true",
                      admissible="UNKNOWN", admissible_close_usd="", reason="UNSUPPORTED_QUOTE_STATUS;INVALID_PRICE;BASIS_FAILURE")
        for row in (missing, basis):
            adjusted = prices.synthetic_transform(row, kind="closes", bps=3, origin="SYNTHETIC")
            self.assertEqual((adjusted["source_close_usd"], adjusted["admissible_close_usd"], adjusted["admissible"]), ("", "", "UNKNOWN"))
        pfe = mark(signal="2020-11-30", security_id="CUSIP.717081103", active="0", signal_at_utc="2020-11-30T23:00:00+00:00",
                   next_session="2020-12-01", mark_usd="", admission="UNKNOWN", nominal_mark_admitted="0",
                   mark_status="insufficient_published_nominal_anchors")
        adjusted = prices.synthetic_transform(pfe, kind="marks", bps=3, origin="SYNTHETIC")
        self.assertEqual((adjusted["mark_usd"], adjusted["admission"]), ("", "UNKNOWN"))

    def test_zero_factor_is_exact_and_preserves_input_text(self):
        source = [close(source_close_usd="100.000", admissible_close_usd="100.000")]
        result = prices._transform(source, "closes", Fraction(1) + Fraction(0, 10000))
        self.assertEqual(result, source)
        self.assertIsNot(result[0], source[0])

    def test_bad_status_duplicate_key_and_bad_dates_are_structured_stop(self):
        bad = close(admissible="UNKNOWN", admissible_close_usd="1", reason="SOURCE_MISSING")
        with self.assertRaises(prices.Stop) as caught:
            prices._transform([bad], "closes", Fraction(1))
        self.assertEqual(caught.exception.key, {"signal": bad["signal"], "date": bad["date"], "security_id": bad["security_id"]})
        self.assertEqual(caught.exception.action, "validate_source")
        self.assertIn("contradictory", caught.exception.reason)
        candidate = close(source_close_usd="1", admissible_close_usd="", admissible="UNKNOWN", reason="SOURCE_MISSING",
                          source_rows="0", source_status="", share_factor_from_anchor="", cash_failure="", basis_failure="")
        with self.assertRaisesRegex(prices.Stop, "contradictory missing"):
            prices._transform([candidate], "closes", Fraction(1))
        with self.assertRaises(prices.Stop) as caught:
            prices._transform([close(), close()], "closes", Fraction(1))
        self.assertEqual(caught.exception.key["security_id"], "CUSIP.SYNTH")
        with self.assertRaises(prices.Stop):
            prices._transform([mark(signal_at_utc="2020-05-29T22:00:00+00:00")], "marks", Fraction(1))
        with self.assertRaises(prices.Stop):
            prices._transform([close(date="2020-12-31")], "closes", Fraction(1))

    def test_nonzero_adjustment_cannot_claim_historical_origin(self):
        for bps, origin in ((1, "REAL"), (0, "SYNTHETIC"), (-10000, "SYNTHETIC"), (True, "SYNTHETIC")):
            with self.subTest(bps=bps, origin=origin), self.assertRaises(prices.Stop):
                prices.synthetic_transform(close(), kind="closes", bps=bps, origin=origin)


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reads = []
        original_read = Path.read_bytes

        def recorded_read(path):
            reads.append(path.resolve())
            return original_read(path)

        with patch.object(Path, "read_bytes", new=recorded_read):
            cls.nominal = prices.build(ROOT, "nominal", trusted_marks_sha256=prices.MARKS_SHA256,
                                       trusted_closes_sha256=prices.CLOSES_SHA256)
            counts = Counter()
            multiply = prices._multiply

            def counted(value, factor, key, field):
                if value:
                    counts[field] += 1
                    if factor != Fraction(1) + Fraction(0, 10000):
                        raise AssertionError("wrong zero factor")
                return multiply(value, factor, key, field)

            with patch.object(prices, "_multiply", new=counted):
                cls.zero = prices.build(ROOT, "zero", trusted_marks_sha256=prices.MARKS_SHA256,
                                        trusted_closes_sha256=prices.CLOSES_SHA256)
        cls.reads = reads
        cls.counts = counts

    def test_each_build_rereads_both_sources_and_zero_multiplies_all_values(self):
        self.assertEqual(self.reads.count((ROOT / prices.MARKS_PATH).resolve()), 2)
        self.assertEqual(self.reads.count((ROOT / prices.CLOSES_PATH).resolve()), 2)
        self.assertEqual(self.counts, {"mark_usd": 489, "source_close_usd": 10289, "admissible_close_usd": 10276})
        self.assertIsNot(self.nominal, self.zero)
        self.assertEqual(self.nominal.marks_bytes, self.zero.marks_bytes)
        self.assertEqual(self.nominal.closes_bytes, self.zero.closes_bytes)

    def test_path_commitments_differ_when_price_bytes_equal(self):
        self.assertEqual(self.nominal.receipt["commitment_sha256"], "45c348c1651ff076880ac4691ba68d822b84a5d6ec6e9d552e7bd6a6bac46a9b")
        self.assertEqual(self.zero.receipt["commitment_sha256"], "a41ee23207e82cf6fe39016f43b89132c0d7ac2c27ec19092cb01afd0c3fd465")
        self.assertEqual(prices.commitment(self.nominal.receipt), self.nominal.receipt["commitment_sha256"])
        self.assertNotEqual(self.nominal.receipt["commitment_sha256"], self.zero.receipt["commitment_sha256"])
        fake = self.nominal.receipt
        fake["path"] = "zero"
        self.assertEqual(self.nominal.path, "nominal")
        self.assertNotEqual(prices.commitment(fake), self.nominal.receipt["commitment_sha256"])

    def test_dataset_immutable_and_copies_do_not_mutate_source(self):
        coverage = self.zero.coverage
        original = self.zero.coverage[0]["signal"]
        coverage[0]["signal"] = "changed"
        self.assertEqual(self.zero.coverage[0]["signal"], original)
        for field in ("path", "marks_bytes", "closes_bytes", "_receipt", "_coverage", "_sealed"):
            with self.subTest(field=field), self.assertRaises(prices.Stop):
                setattr(self.zero, field, None)
            with self.subTest(delete=field), self.assertRaises(prices.Stop):
                delattr(self.zero, field)
        with self.assertRaises(prices.Stop):
            prices.Dataset(None, "zero", b"", b"", {}, [])

    def test_fixed_coverage_unknown_and_candidate_are_preserved(self):
        self.assertEqual(len(self.zero.coverage), 12)
        self.assertEqual(sum(row["marks_count"] for row in self.zero.coverage), 490)
        self.assertEqual(sum(row["mark_unknown"] for row in self.zero.coverage), 1)
        self.assertEqual(sum(row["closes_count"] for row in self.zero.coverage), 10319)
        self.assertEqual(sum(row["close_unknown"] for row in self.zero.coverage), 43)
        close_rows = list(csv.DictReader(io.StringIO(self.zero.closes_bytes.decode("utf-8"), newline="")))
        cash = [r for r in close_rows if r["reason"] == "CASH_FAILURE"]
        self.assertEqual(len(cash), 13)
        self.assertTrue(all(r["admissible"] == "UNKNOWN" and r["source_close_usd"] and not r["admissible_close_usd"] for r in cash))
        pfe = [r for r in csv.DictReader(io.StringIO(self.zero.marks_bytes.decode("utf-8"), newline="")) if r["security_id"] == "CUSIP.717081103" and r["signal"] == "2020-11-30"]
        self.assertEqual(len(pfe), 1)
        self.assertEqual((pfe[0]["admission"], pfe[0]["mark_usd"]), ("UNKNOWN", ""))

    def test_invalid_external_pin_or_dataset_as_root_stop(self):
        with self.assertRaises(prices.Stop) as caught:
            prices.build(ROOT, "zero", trusted_marks_sha256="0" * 64, trusted_closes_sha256=prices.CLOSES_SHA256)
        self.assertEqual(caught.exception.action, "verify_input_sha")
        with self.assertRaises(prices.Stop):
            prices.build(self.nominal, "zero", trusted_marks_sha256=prices.MARKS_SHA256, trusted_closes_sha256=prices.CLOSES_SHA256)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / prices.MARKS_PATH
            path.parent.mkdir(parents=True)
            path.write_bytes(b"not the pinned source\n")
            with self.assertRaisesRegex(prices.Stop, "SHA mismatch"):
                prices.build(tmp, "nominal", trusted_marks_sha256=prices.MARKS_SHA256, trusted_closes_sha256=prices.CLOSES_SHA256)


if __name__ == "__main__":
    unittest.main(verbosity=2)
