from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from groups import G_FIELDS, summarize, usd_text


def sample_order(
    change,
    signed_qty,
    top_qty,
    *,
    case="NOW",
    model="B",
    status="OK",
    midpoint_cents=10_000,
    mark_cents=10_000,
    spread=Fraction(0),
    depth=Fraction(0),
):
    quantity = abs(signed_qty or 0)
    sign = 1 if change > 0 else -1
    base = Fraction(quantity * midpoint_cents, 100)
    gross = base + sign * (spread + depth)
    return {
        "case": case,
        "model": model,
        "security_id": "X",
        "change": change,
        "metrics": {
            "status": status,
            "signed_qty": signed_qty,
            "remaining_qty": abs(change) - quantity if signed_qty is not None else None,
            "top_qty": top_qty,
            "mark_cents": mark_cents,
            "midpoint_cents": midpoint_cents,
            "arrival_base_usd": base,
            "slippage_bps": (spread + depth) * 10_000 / base if base else None,
            "depth_bps": depth * 10_000 / base if base else None,
            "gross_usd": gross,
            "move_usd": Fraction(sign * quantity * (midpoint_cents - mark_cents), 100),
            "spread_usd": spread,
            "depth_usd": depth,
            "fee_usd": gross / 10_000,
        },
    }


class TestGroups(unittest.TestCase):
    def test_partial_group_uses_known_orders_only(self):
        rows = [
            sample_order(4, 4, 3, midpoint_cents=2500, mark_cents=2501,
                         spread=Fraction(1, 10), depth=Fraction(1, 10)),
            sample_order(6, 2, 1, model="H", depth=Fraction(3, 5)),
            sample_order(5, 0, 2, model="M"),
            sample_order(3, 1, 1, model="M", status="UNKNOWN", depth=Fraction(1)),
        ]
        group, = summarize(rows)
        self.assertEqual(tuple(group), G_FIELDS)
        self.assertEqual(group, {
            "case": "NOW", "trade_side": "BUY", "size_vs_first": "GT",
            "status": "PARTIAL", "orders": 4, "unknown_orders": 1,
            "known_orders": 3, "requested_shares": 18, "known_requested_shares": 15,
            "known_filled_shares": 6, "fill_share": "2/5", "orders_with_fill": 2,
            "full_orders": 1, "partial_orders": 1, "refused_orders": 1,
            "refusal_share": "1/3", "bps_filled_orders": 2, "arrival_base_usd": "300",
            "gross_usd": "300.8", "move_usd": "-0.04", "spread_usd": "0.1",
            "depth_usd": "0.7", "fee_usd": "0.03008", "walk_usd": "0.8",
            "all_in_usd": "0.79008", "slippage_weighted_bps": "80/3",
            "depth_weighted_bps": "70/3", "slippage_median_bps": "25",
            "slippage_p95_bps": "30", "depth_median_bps": "20", "depth_p95_bps": "30",
            "scope": "SYNTHETIC_ONLY",
        })

    def test_unknown_and_refusal_have_distinct_denominators(self):
        unknown, = summarize([sample_order(7, None, None, status="UNKNOWN")])
        refused, = summarize([sample_order(7, 0, 0)])
        self.assertEqual((unknown["size_vs_first"], unknown["status"]), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual((unknown["requested_shares"], unknown["known_requested_shares"]), (7, 0))
        for field in ("fill_share", "refusal_share"):
            self.assertEqual(unknown[field], "UNDEFINED")
        self.assertEqual((refused["size_vs_first"], refused["status"]), ("GT", "OK"))
        self.assertEqual((refused["fill_share"], refused["refusal_share"]), ("0", "1"))
        self.assertEqual((unknown["refused_orders"], refused["refused_orders"]), (0, 1))
        for field in (key for key in G_FIELDS if key.endswith("_usd")):
            self.assertEqual((unknown[field], refused[field]), ("UNKNOWN", "0"))
        for field in (key for key in G_FIELDS if key.endswith("_bps")):
            self.assertEqual((unknown[field], refused[field]), ("UNDEFINED", "UNDEFINED"))

    def test_groups_separate_case_side_and_first_level(self):
        rows = [
            sample_order(-4, -4, 4),
            sample_order(4, 4, 5),
            sample_order(4, 4, 4, case="LAG"),
            sample_order(4, 4, 4),
        ]
        groups = summarize(rows)
        self.assertEqual(groups, summarize(reversed(rows)))
        self.assertEqual(
            [(g["case"], g["trade_side"], g["size_vs_first"]) for g in groups],
            [("LAG", "BUY", "EQ"), ("NOW", "BUY", "EQ"), ("NOW", "BUY", "LT"),
             ("NOW", "SELL", "EQ")],
        )
        self.assertEqual(groups[-1]["known_filled_shares"], 4)
        self.assertEqual(groups[-1]["fill_share"], "1")
        self.assertEqual(summarize([]), [])

    def test_p95_is_nearest_rank_and_median_is_exact(self):
        rows = [sample_order(1, 1, 2, depth=Fraction(rank, 100)) for rank in range(1, 21)]
        group, = summarize(rows)
        self.assertEqual(group["bps_filled_orders"], 20)
        self.assertEqual(group["slippage_median_bps"], "21/2")
        self.assertEqual(group["slippage_p95_bps"], "19")
        self.assertEqual(group["depth_weighted_bps"], "21/2")
        self.assertEqual(group["depth_median_bps"], "21/2")
        self.assertEqual(group["depth_p95_bps"], "19")

    def test_usd_formatting_handles_signed_and_small_amounts(self):
        values = (
            (None, "UNKNOWN"), (0, "0"), (-25, "-25"),
            (Fraction(-125, 64), "-1.953125"), (Fraction(3, 10**12), "0.000000000003"),
        )
        for value, expected in values:
            self.assertEqual(usd_text(value), expected)
        with self.assertRaises(ValueError):
            usd_text(Fraction(1, 3))
        with self.assertRaises(TypeError):
            usd_text(0.1)

    def test_impossible_quantities_are_rejected(self):
        for change, signed_qty in [(0, 0), (1, -1), (-1, 1), (2, 3), (3, None)]:
            with self.subTest(change=change, signed_qty=signed_qty), self.assertRaises(ValueError):
                summarize([sample_order(change, signed_qty, 1)])


if __name__ == "__main__":
    unittest.main()
