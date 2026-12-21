#!/usr/bin/env python3
"""Independent exact-decimal check of the synthetic R23 IOC example.

This is a fixed toy oracle, not a reconstruction of actual Nasdaq executions.
It checks the arithmetic required of all R23 roles; Terra A's separate program
checks the provenance and availability of market snapshots.
"""

from decimal import Decimal as D
from decimal import getcontext
import unittest

getcontext().prec = 50
FEE = D("0.0003")
MID = D("100.00")


def toy_walk(side, quantity, limit, levels):
    """Apply the stated visible-depth/limit convention to synthetic levels."""
    remaining = quantity
    visible = 0
    gross = D("0")
    for price, available in levels:
        eligible = price <= limit if side == "buy" else price >= limit
        if not eligible:
            break
        taken = min(remaining, available)
        visible += taken
        remaining -= taken
        gross += price * taken
        if remaining == 0:
            break

    if remaining == 0:
        status, reason = "FULL", ""
    elif visible == 0:
        status, reason = "REJECT", ""
    else:
        last_price = levels[-1][0]
        depth_exhausted_inside_limit = (
            last_price < limit if side == "buy" else last_price > limit
        )
        status, reason = ("UNKNOWN", "DEPTH") if depth_exhausted_inside_limit else ("PARTIAL", "")
    return {
        "status": status,
        "reason": reason,
        "visible": visible,
        "unfilled_visible": remaining,
        "gross": gross,
        "fee": gross * FEE,
        "vwap": gross / visible if visible else None,
    }


def bps_components(side, best, vwap):
    direction = D("1") if side == "buy" else D("-1")
    spread = D("10000") * direction * (best - MID) / MID
    depth = D("10000") * direction * (vwap - best) / MID
    return spread, depth, spread + depth


class SyntheticControl(unittest.TestCase):
    def setUp(self):
        self.ask = [(D("100.01"), 100), (D("100.03"), 150)]
        self.bid = [(D("99.99"), 100), (D("99.97"), 150)]
        self.assertEqual((self.ask[0][0] + self.bid[0][0]) / 2, MID)

    def test_buy_full(self):
        result = toy_walk("buy", 200, D("100.03"), self.ask)
        self.assertEqual(result, {"status": "FULL", "reason": "", "visible": 200,
                                  "unfilled_visible": 0, "gross": D("20004.00"),
                                  "fee": D("6.0012"), "vwap": D("100.02")})
        self.assertEqual(bps_components("buy", self.ask[0][0], result["vwap"]),
                         (D("1"), D("1"), D("2")))

    def test_sell_full_mirrored(self):
        result = toy_walk("sell", 200, D("99.97"), self.bid)
        self.assertEqual(result, {"status": "FULL", "reason": "", "visible": 200,
                                  "unfilled_visible": 0, "gross": D("19996.00"),
                                  "fee": D("5.9988"), "vwap": D("99.98")})
        self.assertEqual(bps_components("sell", self.bid[0][0], result["vwap"]),
                         (D("1"), D("1"), D("2")))

    def test_partial_at_inclusive_visible_boundary(self):
        for side, limit, levels, gross, fee, vwap in (
            ("buy", D("100.03"), self.ask, D("25005.50"), D("7.50165"), D("100.022")),
            ("sell", D("99.97"), self.bid, D("24994.50"), D("7.49835"), D("99.978")),
        ):
            with self.subTest(side=side):
                result = toy_walk(side, 300, limit, levels)
                self.assertEqual(result, {"status": "PARTIAL", "reason": "", "visible": 250,
                                          "unfilled_visible": 50, "gross": gross,
                                          "fee": fee, "vwap": vwap})

    def test_depth_inside_limit_is_unknown(self):
        for side, limit, levels in (("buy", D("100.04"), self.ask),
                                    ("sell", D("99.96"), self.bid)):
            with self.subTest(side=side):
                result = toy_walk(side, 300, limit, levels)
                self.assertEqual((result["status"], result["reason"], result["visible"],
                                  result["unfilled_visible"]), ("UNKNOWN", "DEPTH", 250, 50))

    def test_limit_rejects_both_sides(self):
        for side, levels in (("buy", self.ask), ("sell", self.bid)):
            with self.subTest(side=side):
                result = toy_walk(side, 300, MID, levels)
                self.assertEqual(result, {"status": "REJECT", "reason": "", "visible": 0,
                                          "unfilled_visible": 300, "gross": D("0"),
                                          "fee": D("0"), "vwap": None})


if __name__ == "__main__":
    unittest.main(verbosity=2)
