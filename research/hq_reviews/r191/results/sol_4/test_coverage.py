"""Авторские проверки покрытия, строгой границы и раздельных версий"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r191 import feed
from r191.results.sol_4.api import coverage, study


def books(version, h=(None, None, None), b=(None, None, None)):
    return {
        book: [
            dict(version=version, book=book, regime=i, weight=feed.WEIGHTS[i],
                 status="PASS" if value is not None else "UNKNOWN",
                 nav_usd=D(value) if value is not None else None)
            for i, value in enumerate(values)
        ]
        for book, values in (("H", h), ("B", b), ("M", (None, None, None)))
    }


class CoverageTests(unittest.TestCase):
    def test_strict_boundary_and_exact_equality_on_unknown_mass(self):
        early = books("R19")
        later = books("R77", h=("1", "1", "1"), b=(None, None, "32"))
        before = deepcopy(later)
        with localcontext() as ctx:
            ctx.prec = 6
            answer = coverage(early, later)
        incomplete = answer["R77"]["B-H"]
        self.assertEqual(answer["status"], "PASS")
        self.assertEqual(incomplete["gap_status"], "UNKNOWN")
        self.assertIsNone(incomplete["log_gap_bp"])
        self.assertEqual(incomplete["unknown_regimes"], [0, 1])
        self.assertEqual(D(incomplete["ratio_boundary"]).quantize(D("0.000000000001")), D("0.0625"))
        self.assertEqual(later, before)
        for q, sign in (
            ("0.0624999999999999999999999999999999", "NEGATIVE"),
            ("0.0625", "ZERO"),
            ("0.0625000000000000000000000000000001", "POSITIVE"),
        ):
            with self.subTest(q=q):
                # Только вымышленная пара с заранее известным точным порогом 1/16
                full = books("R77", h=("1", "1", "1"), b=(q, q, "32"))
                point = coverage(early, full)["R77"]["B-H"]
                self.assertEqual(point["gap_sign"], sign)
                self.assertEqual(point["gap_status"], "PASS")
                self.assertIsNone(point["ratio_boundary"])
                if sign == "ZERO":
                    self.assertEqual(D(point["log_gap_bp"]), 0)

    def test_empty_paired_mass_does_not_determine_gap(self):
        early = books("R19", h=("8", "9", "10"))
        result = coverage(early, books("R77"))["R19"]["H-M"]
        self.assertEqual(D(result["paired_mass"]), 0)
        self.assertEqual(D(result["unknown_mass"]), 1)
        self.assertEqual(D(result["known_log_contribution_bp"]), 0)
        self.assertEqual(D(result["ratio_boundary"]), 1)
        self.assertIsNone(result["paired_gap_sign"])
        self.assertEqual(result["gap_status"], "UNKNOWN")
        self.assertIsNone(result["log_gap_bp"])

    def test_mixed_versions_and_nonpositive_capital_stop(self):
        early, later = books("R19"), books("R77")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            coverage(later, early)
        later["B"][2].update(status="PASS", nav_usd=D(0))
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            coverage(early, later)

    def test_published_comparison_and_omissions(self):
        actual = study()
        old, new = (actual[v]["B-H"] for v in ("R19", "R77"))
        self.assertEqual(old["regime_signs"], dict.fromkeys(("0", "1", "2"), "POSITIVE"))
        self.assertEqual(D(old["log_gap_bp"]).quantize(D("0.000001")), D("378.482961"))
        self.assertEqual(new["paired_regimes"], [2])
        self.assertEqual(D(new["known_log_contribution_bp"]).quantize(D("0.000001")), D("47.161310"))
        self.assertEqual(D(new["ratio_boundary"]).quantize(D("0.000000001")), D("0.991546894"))
        self.assertEqual(new["gap_status"], "UNKNOWN")
        hidden = actual["leave_one_out"]
        self.assertEqual(hidden["most_vulnerable_regime"], 1)
        self.assertEqual(D(hidden["rows"][1]["ratio_boundary"]).quantize(D("0.000000001")), D("0.978235508"))
        same_mask = actual["r19_with_r77_mask"]
        self.assertEqual(same_mask["paired_regimes"], new["paired_regimes"])
        self.assertEqual(D(same_mask["ratio_boundary"]).quantize(D("0.000000001")), D("0.987767484"))


if __name__ == "__main__":
    unittest.main()
