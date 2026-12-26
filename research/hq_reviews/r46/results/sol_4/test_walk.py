from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from walk import measure, walk


def quotes(*sizes, arrival_ms=0):
    bids = (99, 96, 91, 85)
    asks = (101, 104, 109, 115)
    return [
        {
            "arrival_ms": arrival_ms,
            "level": index + 1,
            "bid_cents": bids[index],
            "bid_qty": size,
            "ask_cents": asks[index],
            "ask_qty": size,
        }
        for index, size in enumerate(sizes)
    ]


class WalkTest(unittest.TestCase):
    def test_buy_by_price_through_inclusive_limit(self):
        rows = quotes(3, 5, 7, 9)
        result = walk(8, 104, 98, 0, reversed(rows))
        self.assertEqual((result["status"], result["remaining_qty"]), ("OK", 0))
        self.assertEqual(result["reason"], "")
        self.assertEqual(result["signed_qty"], 8)
        self.assertEqual([row["signed_qty"] for row in result["slices"]], [3, 5, 0, 0])
        self.assertEqual(result["top_qty"], 3)
        self.assertEqual(result["last_price_cents"], 104)
        self.assertEqual(result["vwap_cents"], Fraction(823, 8))
        self.assertEqual(result["gross_usd"], Fraction(823, 100))
        self.assertEqual(result["move_usd"], Fraction(16, 100))
        self.assertEqual(result["spread_usd"], Fraction(8, 100))
        self.assertEqual(result["depth_usd"], Fraction(15, 100))
        self.assertEqual(result["fee_usd"], Fraction(2469, 1_000_000))
        self.assertEqual(result["arrival_base_usd"], 8)
        self.assertEqual(result["slippage_bps"], Fraction(575, 2))
        self.assertEqual(result["depth_bps"], Fraction(375, 2))
        self.assertEqual(walk(8, 104, 98, 0, rows), result)
        self.assertEqual(rows, quotes(3, 5, 7, 9))

    def test_sell_by_price_partial_at_limit(self):
        result = walk(-10, 96, 98, 0, quotes(3, 5, 7, 9))
        self.assertEqual((result["status"], result["remaining_qty"]), ("OK", 2))
        self.assertEqual(result["signed_qty"], -8)
        self.assertEqual([row["signed_qty"] for row in result["slices"]], [-3, -5, 0, 0])
        self.assertEqual(result["last_price_cents"], 96)
        self.assertEqual(result["vwap_cents"], Fraction(777, 8))
        self.assertEqual(result["gross_usd"], Fraction(777, 100))
        self.assertEqual(result["move_usd"], Fraction(-16, 100))
        self.assertEqual(result["spread_usd"], Fraction(8, 100))
        self.assertEqual(result["depth_usd"], Fraction(15, 100))
        self.assertEqual(result["fee_usd"], Fraction(2331, 1_000_000))
        self.assertEqual(result["slippage_bps"], Fraction(575, 2))
        self.assertEqual(result["depth_bps"], Fraction(375, 2))
        mark_sale_usd = Fraction(8 * 98, 100)
        self.assertEqual(
            result["move_usd"] + result["spread_usd"] + result["depth_usd"],
            mark_sale_usd - result["gross_usd"],
        )

    def test_walk_uses_only_requested_side_quantity(self):
        rows = quotes(2, 1, 1, 1)
        rows[0]["bid_qty"] = 1
        rows[0]["ask_qty"] = 6
        buy = walk(4, 101, 100, 0, rows)
        sell = walk(-4, 99, 100, 0, rows)
        self.assertEqual((buy["top_qty"], buy["signed_qty"]), (6, 4))
        self.assertEqual((sell["top_qty"], sell["signed_qty"]), (1, -1))

    def test_zero_fill_at_limit_frontier(self):
        result = walk(7, 100, 100, 0, quotes(5, 1, 4, 8))
        self.assertEqual((result["status"], result["remaining_qty"]), ("OK", 7))
        self.assertEqual(result["signed_qty"], 0)
        for key in ("last_price_cents", "vwap_cents", "slippage_bps", "depth_bps"):
            self.assertIsNone(result[key])
        for key in ("gross_usd", "move_usd", "spread_usd", "depth_usd", "fee_usd", "arrival_base_usd"):
            self.assertEqual(result[key], 0)

    def test_exact_arrival_without_fallback(self):
        rows = quotes(5, 5, 5, 5, arrival_ms=0) + quotes(1, 1, 1, 1, arrival_ms=200)
        self.assertEqual(walk(2, 110, 100, 200, rows)["top_qty"], 1)
        result = walk(2, 110, 100, 100, rows)
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "NO_SNAPSHOT_AT_ARRIVAL"))
        self.assertIsNone(result["signed_qty"])
        self.assertIsNone(result["remaining_qty"])
        self.assertIsNone(result["fee_usd"])
        self.assertEqual(result["slices"], [])

    def test_gap_preserves_prefix_and_unknown_tail(self):
        rows = quotes(3, 5, 7, 9)
        result = walk(8, 104, 100, 0, [rows[0], rows[2], rows[3]])
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "MISSING_LEVEL"))
        self.assertEqual(result["signed_qty"], 3)
        self.assertIsNone(result["remaining_qty"])
        self.assertEqual(result["gross_usd"], Fraction(303, 100))
        self.assertEqual(
            [(row["level"], row["signed_qty"]) for row in result["slices"]],
            [(1, 3), (3, None), (4, None)],
        )

    def test_gap_does_not_change_resolved_order(self):
        rows = quotes(3, 5, 7, 9)
        for change, limit, remainder, first_fill in ((2, 104, 0, 2), (8, 100, 8, 0)):
            with self.subTest(change=change, limit=limit):
                result = walk(change, limit, 100, 0, [rows[0], rows[2], rows[3]])
                self.assertEqual((result["status"], result["remaining_qty"]), ("OK", remainder))
                self.assertEqual([row["signed_qty"] for row in result["slices"]], [first_fill, 0, 0])

    def test_missing_best_is_unknown(self):
        result = walk(4, 104, 100, 0, quotes(3, 5, 7, 9)[1:])
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "MISSING_LEVEL"))
        self.assertIsNone(result["signed_qty"])
        self.assertIsNone(result["top_qty"])
        self.assertIsNone(result["midpoint_cents"])
        self.assertIsNone(result["gross_usd"])

    def test_exhausted_visible_depth_does_not_prove_remainder(self):
        rows = quotes(1, 1, 1, 1)
        result = walk(5, 115, 100, 0, rows)
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "VISIBLE_DEPTH_EXHAUSTED"))
        self.assertEqual((result["signed_qty"], result["remaining_qty"]), (4, None))
        self.assertEqual(result["last_price_cents"], 115)
        self.assertEqual(walk(4, 115, 100, 0, rows)["remaining_qty"], 0)
        self.assertEqual(walk(5, 114, 100, 0, rows)["remaining_qty"], 2)
        truncated = walk(5, 114, 100, 0, rows[:3])
        self.assertEqual((truncated["status"], truncated["reason"]), ("UNKNOWN", "MISSING_LEVEL"))
        self.assertIsNone(truncated["remaining_qty"])

    def test_observed_zero_quantity_is_a_level(self):
        result = walk(3, 109, 100, 0, quotes(1, 0, 2, 3))
        self.assertEqual((result["status"], result["remaining_qty"]), ("OK", 0))
        self.assertEqual([row["signed_qty"] for row in result["slices"]], [1, 0, 2, 0])
        self.assertEqual(result["last_price_cents"], 109)

    def test_bad_snapshot_raises(self):
        rows = quotes(1, 2, 3, 4)
        crossed = {**rows[0], "bid_cents": 102}
        nonmonotone = {**rows[2], "ask_cents": 104}
        negative_quantity = {**rows[1], "bid_qty": -1}
        for bad_rows in (
            [crossed, *rows[1:]],
            [*rows, rows[1]],
            [*rows[:2], nonmonotone, rows[3]],
            [rows[0], negative_quantity, *rows[2:]],
        ):
            with self.subTest(bad_rows=bad_rows), self.assertRaises(ValueError):
                walk(1, 104, 100, 0, bad_rows)

    def test_locked_book_and_half_cent_midpoint(self):
        rows = quotes(5, 5, 5, 5)
        rows[0]["bid_cents"] = rows[0]["ask_cents"]
        locked = walk(1, 101, 100, 0, rows)
        self.assertEqual(locked["spread_usd"], 0)
        self.assertEqual(locked["slippage_bps"], 0)
        rows[0]["bid_cents"] = 100
        half = walk(-1, 100, 101, 0, rows)
        self.assertEqual(half["midpoint_cents"], Fraction(201, 2))
        self.assertEqual(half["slippage_bps"], Fraction(10_000, 201))
        self.assertEqual(half["move_usd"], Fraction(1, 200))
        self.assertEqual(half["spread_usd"], Fraction(1, 200))

    def test_measure_direct_ignores_zero_tail(self):
        result = measure(-5, 201, Fraction(399, 2), 198, [(198, 2), (195, 1), (185, 0)])
        self.assertEqual(result["signed_qty"], -3)
        self.assertEqual(result["last_price_cents"], 195)
        self.assertEqual(result["vwap_cents"], 197)
        self.assertEqual(result["gross_usd"], Fraction(591, 100))
        self.assertEqual(result["move_usd"], Fraction(9, 200))
        self.assertEqual(result["spread_usd"], Fraction(9, 200))
        self.assertEqual(result["depth_usd"], Fraction(3, 100))
        self.assertEqual(result["fee_usd"], Fraction(1773, 1_000_000))
        with self.assertRaises(ValueError):
            measure(-2, 201, 200, 198, [(198, 3)])


if __name__ == "__main__":
    unittest.main()
