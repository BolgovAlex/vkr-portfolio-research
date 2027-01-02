from decimal import Decimal as D, localcontext
from unittest import TestCase

from api import _offset, _tariff, feed, money, study


def equal_capitals():
    route = {
        "B-M": {"B-H": 1, "H-M": 1},
        "H-M": {"H-M": 1},
        "B-H": {"B-H": 1},
        "H-E": {"H-E": 1},
        "B-E": {"B-H": 1, "H-E": 1},
        "M-E": {"H-E": 1, "H-M": -1},
    }
    parts = ("selection_usd", "equity_usd", "fee_usd")
    zero_bounds = {"low": "0", "high": "0"}
    pairs = {}
    for pair, legs in route.items():
        factor = sum(legs.values())
        pairs[pair] = {
            "delta_usd": "0",
            "paid_delta_usd": "0",
            "components": dict(zip(parts, (str(k * factor) for k in (-2, 1, 1)), strict=True)),
            "route": legs,
            "fee10_year_pct": zero_bounds,
            "fee10_delta_usd": zero_bounds,
        }
    books = {name: {"nav_usd": "100", "fees_usd": "0"} for name in feed.BOOKS}
    return {"id": "STRICT", "months": 270, "books": books, "pairs": pairs}


class MoneyTests(TestCase):
    def test_strict_key_number_and_route(self):
        report = study()
        self.assertEqual(set(report), {"cases", "bridge", "summary", "panel"})
        self.assertEqual(tuple(report["cases"]), ("STRICT", "FLAT"))
        bm = report["cases"]["STRICT"]["pairs"]["B-M"]
        self.assertEqual(D(bm["selection_usd"]).quantize(D(".01")), D("-119933.81"))
        self.assertEqual(D(bm["delta_usd"]), D("-77227.08710308222"))
        with localcontext() as ctx:
            ctx.prec = 65
            q = (D("1.005") ** 45).sqrt()
            reference = q * D("382046.79148201045") - D("304819.70437892823")
            self.assertLess(abs(D(bm["selection_gap_usd"]) - reference), D(".000001"))
        self.assertEqual(bm["route"], {"B-H": 1, "H-M": 1})
        self.assertLess(abs(D(bm["route_residual_usd"])), D(".000001"))
        self.assertIs(bm["fee10_same_sign"], True)
        self.assertEqual(bm["fee10_growth"]["B-M"]["status"], "EXCLUDED")
        self.assertEqual(bm["fee10_growth"]["M-B"]["status"], "GUARANTEED")
        self.assertEqual(len(report["panel"]["rows"]), 12)
        self.assertTrue(all(len(row) == len(report["panel"]["columns"]) == 6 for row in report["panel"]["rows"]))

    def test_equal_capitals_allow_canceling_components(self):
        case = equal_capitals()
        result = money(case)
        row = result["pairs"]["B-M"]
        self.assertEqual(row["status"], "OK")
        self.assertEqual(D(row["scale_usd"]), D(100))
        self.assertEqual(D(row["route_components_usd"]["selection_usd"]), D(-4))
        self.assertEqual((D(row["route_total_usd"]), D(row["route_residual_usd"])), (D(0), D(0)))
        self.assertEqual(D(row["selection_gap_usd"]), D(row["target_delta_usd"]))
        self.assertEqual(D(result["pairs"]["M-E"]["route_total_usd"]), D(0))
        case["pairs"]["M-E"]["route"] = {"H-E": 1, "H-M": 1}
        with self.assertRaisesRegex(ValueError, "^STOP"):
            money(case)

    def test_inclusive_forward_threshold_and_reciprocal_reverse(self):
        equal = {"fee10_year_pct": {"low": "0.499999999999999999", "high": "0.5"}}
        row = _tariff("B-M", equal, D(1))
        self.assertEqual(row["fee10_growth"]["B-M"],
                         {"status": "UNKNOWN", "guaranteed": False, "allowed_by_bounds": True})
        reverse = {"fee10_year_pct": {"low": "-0.497512437810945274", "high": "-0.497512437810945273"}}
        result = _tariff("B-M", reverse, D(-1))
        self.assertEqual(result["fee10_growth"]["M-B"],
                         {"status": "UNKNOWN", "guaranteed": False, "allowed_by_bounds": True})
        self.assertEqual(result["fee10_growth"]["B-M"]["status"], "EXCLUDED")
        self.assertTrue(result["fee10_same_sign"])

    def test_offset_needs_an_adverse_selection_component(self):
        row = {"selection_usd": "10", "equity_usd": "5", "fee_usd": "-1", "delta_usd": "14"}
        result = _offset(row)
        self.assertEqual(result["compensation_status"], "NOT_APPLICABLE")
        self.assertIsNone(result["equity_offset_pct"])
        self.assertEqual(money({"id": "STRICT"})["status"], "UNKNOWN")
