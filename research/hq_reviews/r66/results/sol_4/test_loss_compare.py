from fractions import Fraction
import unittest
from xml.etree import ElementTree

from loss_compare import loss_compare, pair_losses, pinball, timing_svg


def observation(signal, security_id, aligned, calendar, status="CONDITIONAL"):
    return {
        "signal": signal, "security_id": security_id, "status": status,
        "h": (Fraction(0),) * 3, "b": (Fraction(1),) * 3,
        "aligned": Fraction(aligned) if aligned is not None else None,
        "calendar": Fraction(calendar) if calendar is not None else None,
    }


class PriceLossTest(unittest.TestCase):
    def test_exact_pinball_values_in_basis_points(self):
        y = Fraction(1, 5)
        self.assertEqual(pinball(y, Fraction(0), Fraction(1, 20)), Fraction(1, 100))
        self.assertEqual(pinball(y, y, Fraction(1, 20)), 0)
        self.assertEqual(pinball(y, Fraction(1), Fraction(19, 20)), Fraction(1, 25))
        losses = pair_losses(observation("2020-01-31", "one", y, Fraction(2, 5)))
        self.assertEqual(losses["aligned_b_bp"], 4000)
        self.assertEqual(losses["aligned_h_bp"], 1000)
        self.assertEqual(losses["aligned_loss_bp"], 3000)
        self.assertEqual(losses["calendar_loss_bp"], 1000)
        self.assertEqual(
            sum(Fraction(losses[f"calendar_minus_aligned_{field}"]) for field in ("d05_bp", "d50_bp", "d95_bp")) / 3,
            losses["calendar_minus_aligned_bp"],
        )

    def test_equal_date_weight_and_issuer_contribution(self):
        observations = [
            observation("2020-01-31", "one", 0, 1),
            observation("2020-01-31", "two", 0, 1),
            observation("2020-02-28", "one", 1, 1),
        ]
        result = loss_compare(observations)
        overall = result["summary"]["overall"]
        self.assertEqual(overall["aligned_loss_bp"], 0)
        self.assertEqual(overall["calendar_loss_bp"], -5000)
        self.assertEqual(overall["key_strict_flips"], 2)
        self.assertEqual(overall["date_strict_flips"], 1)
        self.assertEqual(result["summary"]["issuer_strict_flips"], 1)
        issuers = result["rows"]["price_loss_by_issuer.csv"]
        self.assertEqual(sum(Fraction(row["weight_in_date_equal_mean"]) for row in issuers), 1)
        for field in ("aligned_loss_bp", "calendar_loss_bp", "calendar_minus_aligned_bp"):
            self.assertEqual(sum(Fraction(row[f"contribution_{field}"]) for row in issuers), overall[field])

    def test_gross_missing_and_incomplete_masks(self):
        observations = [
            observation("2020-01-31", "one", 0, 1),
            observation("2020-01-31", "two", 1, 0, "UNKNOWN"),
            observation("2020-02-28", "three", None, 1, "UNKNOWN"),
            observation("2020-11-30", "four", 0, 1, "INCOMPLETE"),
        ]
        result = loss_compare(observations)
        self.assertEqual(result["summary"]["completed_keys"], 3)
        self.assertEqual(result["summary"]["gross_unknown_with_price_endpoints"], 1)
        self.assertEqual(result["summary"]["endpoint_unknown_excluded"], 1)
        self.assertEqual(result["summary"]["incomplete_excluded"], 1)
        self.assertEqual(result["summary"]["overall"]["paired_pairs"], 2)
        self.assertEqual(result["summary"]["conditional_only"]["paired_pairs"], 1)
        self.assertEqual(result["summary"]["overall"]["paired_dates"], 1)
        unknown = result["loss_by_key"]["2020-02-28", "three"]
        self.assertEqual((unknown["aligned_loss_bp"], unknown["calendar_loss_bp"]), ("UNKNOWN", "UNKNOWN"))
        self.assertNotIn(("2020-11-30", "four"), result["loss_by_key"])

    def test_ties_do_not_count_as_strict_flips(self):
        observations = [
            observation("2020-01-31", "one", 0, Fraction(1, 2)),
            observation("2020-01-31", "two", Fraction(1, 2), 1),
        ]
        result = loss_compare(observations)
        self.assertEqual(result["summary"]["overall"]["key_strict_flips"], 0)
        self.assertEqual(result["summary"]["overall"]["key_tie_transitions"], 2)
        self.assertEqual(result["summary"]["overall"]["date_strict_flips"], 1)

    def test_svg_is_well_formed_for_known_and_blank_inputs(self):
        for records in (
            [observation("2020-01-31", "one", 0, 1)],
            [observation("2020-01-31", "one", None, 1, "UNKNOWN")],
        ):
            root = ElementTree.fromstring(timing_svg(loss_compare(records)))
            self.assertTrue(root.tag.endswith("svg"))
            self.assertIn("viewBox", root.attrib)


if __name__ == "__main__":
    unittest.main()
