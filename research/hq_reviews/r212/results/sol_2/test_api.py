import unittest

from api import _fee_example, _money_band, capital, feed


def _band(low, high):
    return {"nav_lo": low, "nav_hi": high, "turn_lo": "15.5", "turn_hi": "16.2"}


def _book(book, base, paid, free, paid_reference, ten_bp):
    bands = {str(rate): _band("95", "132") for rate in feed.RATES}
    bands["10"] = _band(*ten_bp)
    return {
        "book": book,
        "nav": base,
        "fees": paid,
        "bands": bands,
        "archive": {
            "FREE": {"fee_bp": 0, "slip_bp": 0, "nav": free},
            "0": {"fee_bp": 3, "slip_bp": 0, "nav": paid_reference},
            "10": {"fee_bp": 3, "slip_bp": 10, "nav": "96"},
        },
    }


def _case():
    return {
        "id": "STRICT/H-M",
        "period": "STRICT",
        "pair": "H-M",
        "end": "2019-06-28",
        "months": 270,
        "ready": 205,
        "left": _book("H", "120", "3", "130", "119.99999998", ("100", "110")),
        "right": _book("M", "115", "4", "120", "115", ("106", "108")),
    }


class CapitalTest(unittest.TestCase):
    def test_pair_uses_opposite_ends_and_original_difference(self):
        result = capital(_case())
        self.assertEqual(result["status"], "OK")
        self.assertEqual(set(result["levels"]), {str(rate) for rate in feed.RATES})
        level = result["levels"]["10"]
        for field, low, high in [
            ("delta_usd", "-8", "4"),
            ("change_usd", "-13", "-1"),
            ("left_loss_usd", "10", "20"),
            ("right_loss_usd", "7", "9"),
        ]:
            with self.subTest(field=field):
                self.assertEqual(level[field], {"low": low, "high": high})
        self.assertNotIn("archive", level)

    def test_archive_anchors_and_sign_of_fee_comparison(self):
        case = _case()
        case["left"]["bands"]["0"] = _band("129", "131")
        result = capital(case)
        self.assertEqual(result["levels"]["0"]["archive"]["key"], "FREE")
        self.assertEqual(result["levels"]["3"]["archive"]["left_nav"], "119.999999980")
        self.assertEqual(result["levels"]["0"]["left_loss_usd"], {"low": "-11", "high": "-9"})
        self.assertEqual(result["baseline"]["left_nav"], "120")
        self.assertEqual(result["baseline"]["paid_delta_usd"], "-1")
        self.assertEqual(result["baseline"]["drag_delta_usd"], "5")

    def test_missing_bound_preserves_the_known_side(self):
        case = _case()
        del case["left"]["bands"]["10"]["nav_hi"]
        result = capital(case)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["levels"]["10"]["delta_usd"], {"low": "-8", "high": None})

    def test_bad_bound_or_reference_stops(self):
        case = _case()
        case["left"]["bands"]["10"] = _band("110", "100")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            capital(case)
        case = _case()
        case["left"]["archive"]["0"]["slip_bp"] = 10
        with self.assertRaisesRegex(ValueError, "^STOP"):
            capital(case)

    def test_rounding_is_outward_on_both_sides_of_zero(self):
        self.assertEqual(_money_band({"low": "-0.001", "high": "0.001"}), "от -0,01 до 0,01")

    def test_same_fee_can_have_different_final_drag(self):
        example = _fee_example()
        self.assertEqual(example["free_end_usd"], 200)
        self.assertEqual(example["fee_paid_each_usd"], 3)
        self.assertEqual((example["early_end_usd"], example["late_end_usd"]), (194, 197))
        self.assertEqual((example["early_drag_usd"], example["late_drag_usd"]), (6, 3))


if __name__ == "__main__":
    unittest.main()
