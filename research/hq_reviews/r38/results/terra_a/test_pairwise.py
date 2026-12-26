"""Независимый перебор искусственных книг для точного модуля R38."""

import itertools
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

# Режим -I исключает каталог теста из sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pairwise


def book(model, nav, positions):
    return {"model": model, "nav_cents": Fraction(nav), "positions": positions}


def position(sid, q, s, limit, price):
    return {"security_id": sid, "Q": q, "S": s, "L": limit, "P": price}


def values(a, b, ka, kb):
    losses = []
    for data, counts in ((a, ka), (b, kb)):
        mark = sum(p["Q"] * p["S"] for p in data["positions"])
        gross = sum(
            counts.get(p["security_id"], 0) * p["P"]
            + (p["Q"] - counts.get(p["security_id"], 0)) * p["L"]
            for p in data["positions"]
        )
        losses.append(Fraction(mark) - Fraction(9997, 10000) * gross)
    delta = a["nav_cents"] - losses[0] - b["nav_cents"] + losses[1]
    return losses[0], losses[1], delta


def brute(a, b, mode, cap):
    ap = {p["security_id"]: p for p in a["positions"]}
    bp = {p["security_id"]: p for p in b["positions"]}
    ids = sorted(ap.keys() | bp.keys())
    if mode == "COMMON":
        domains = [range(max(ap.get(sid, {}).get("Q", 0), bp.get(sid, {}).get("Q", 0)) + 1) for sid in ids]
        vectors = (
            ({sid: min(d, ap.get(sid, {}).get("Q", 0)) for sid, d in zip(ids, depths)},
             {sid: min(d, bp.get(sid, {}).get("Q", 0)) for sid, d in zip(ids, depths)})
            for depths in itertools.product(*domains)
        )
    else:
        a_domains = [range(ap.get(sid, {}).get("Q", 0) + 1) for sid in ids]
        b_domains = [range(bp.get(sid, {}).get("Q", 0) + 1) for sid in ids]
        vectors = ((dict(zip(ids, da)), dict(zip(ids, db)))
                   for da in itertools.product(*a_domains) for db in itertools.product(*b_domains))
    limit_a = Fraction(sum(p["Q"] * p["S"] for p in ap.values()), 1000)
    limit_b = Fraction(sum(p["Q"] * p["S"] for p in bp.values()), 1000)
    out = set()
    for ka, kb in vectors:
        loss_a, loss_b, delta = values(a, b, ka, kb)
        if not cap or (loss_a <= limit_a and loss_b <= limit_b):
            out.add(delta)
    return out


class PairwiseTests(unittest.TestCase):
    def assert_witness(self, a, b, mode, cap, w, expected):
        ap = {p["security_id"]: p for p in a["positions"]}
        bp = {p["security_id"]: p for p in b["positions"]}
        ids = ap.keys() | bp.keys()
        self.assertEqual(w["mode"], mode)
        self.assertEqual(w["k_a"].keys(), ids)
        self.assertEqual(w["k_b"].keys(), ids)
        for sid in ids:
            qa = ap.get(sid, {}).get("Q", 0)
            qb = bp.get(sid, {}).get("Q", 0)
            if mode == "COMMON":
                depth = w["depth"][sid]
                self.assertTrue(0 <= depth <= max(qa, qb))
                self.assertEqual(w["k_a"][sid], min(depth, qa))
                self.assertEqual(w["k_b"][sid], min(depth, qb))
            else:
                self.assertEqual(w["k_a"][sid], w["depth_a"][sid])
                self.assertEqual(w["k_b"][sid], w["depth_b"][sid])
                self.assertTrue(0 <= w["k_a"][sid] <= qa)
                self.assertTrue(0 <= w["k_b"][sid] <= qb)
        loss_a, loss_b, delta = values(a, b, w["k_a"], w["k_b"])
        self.assertEqual((w["loss_a_cents"], w["loss_b_cents"], w["delta_cents"]), (loss_a, loss_b, expected))
        self.assertEqual(delta, expected)
        self.assertEqual(sum((v["loss_a_cents"] for v in w["per_security"].values()), Fraction(0)), loss_a)
        self.assertEqual(sum((v["loss_b_cents"] for v in w["per_security"].values()), Fraction(0)), loss_b)
        self.assertEqual(sum((v["delta_adjustment_cents"] for v in w["per_security"].values()), Fraction(0)), loss_b - loss_a)
        if cap:
            self.assertLessEqual(loss_a, Fraction(sum(p["Q"] * p["S"] for p in ap.values()), 1000))
            self.assertLessEqual(loss_b, Fraction(sum(p["Q"] * p["S"] for p in bp.values()), 1000))

    def compare_brute(self, a, b):
        for mode, cap in itertools.product(("COMMON", "INDEPENDENT"), (False, True)):
            with self.subTest(mode=mode, cap=cap, a=a, b=b):
                expected = brute(a, b, mode, cap)
                result = pairwise.analyze(a, b, mode, cap)
                self.assertEqual(result["execution_status"], "UNKNOWN")
                self.assertEqual(result["depth_status"], "UNKNOWN")
                self.assertEqual(result["initial_nav_delta_cents"], a["nav_cents"] - b["nav_cents"])
                if not expected:
                    self.assertEqual(result["status"], "NO_FEASIBLE")
                    self.assertIsNone(result["min_delta_cents"])
                    self.assertIsNone(result["max_delta_cents"])
                    self.assertEqual(result["zero_status"], "NOT_DEFINED")
                    continue
                self.assertEqual(result["status"], "OK")
                self.assertEqual(result["min_delta_cents"], min(expected))
                self.assertEqual(result["max_delta_cents"], max(expected))
                self.assertEqual(result["strict_sign_change"], min(expected) < 0 < max(expected))
                self.assertEqual(result["zero_status"], "ATTAINABLE" if 0 in expected else "NOT_ATTAINABLE")
                self.assert_witness(a, b, mode, cap, result["min_witness"], min(expected))
                self.assert_witness(a, b, mode, cap, result["max_witness"], max(expected))
                if 0 in expected:
                    self.assert_witness(a, b, mode, cap, result["zero_witness"], Fraction(0))
                else:
                    self.assertIsNone(result["zero_witness"])

    def test_synthetic_books_against_exhaustive_enumeration(self):
        rng = random.Random(7738)
        for _ in range(120):
            pa, pb = [], []
            for sid in ("X", "Y", "Z"):
                s = 9997 + rng.randrange(-8, 9)
                limit = s - rng.randrange(0, 13)
                price = limit + rng.randrange(0, 9)
                qa, qb = rng.randrange(0, 4), rng.randrange(0, 4)
                if qa:
                    pa.append(position(sid, qa, s, limit, price))
                if qb:
                    pb.append(position(sid, qb, s, limit, price))
            a = book("A", Fraction(100_000 * rng.randrange(1, 3) + rng.randrange(-10, 11), rng.choice((1, 2, 3))), pa)
            b = book("B", Fraction(100_000 * rng.randrange(1, 3) + rng.randrange(-10, 11), rng.choice((1, 2, 3))), pb)
            self.compare_brute(a, b)

    def test_common_depth_lifting_equal_and_missing_positions(self):
        a = book("A", 30000, [position("X", 2, 10000, 9998, 10000), position("A_ONLY", 1, 9997, 9990, 9997)])
        b = book("B", 30000, [position("X", 1, 10000, 9998, 10000), position("B_ONLY", 2, 9997, 9990, 9997)])
        low = values(a, b, {"X": 0}, {"X": 0})
        raised = values(a, b, {"X": 1}, {"X": 1})
        self.assertEqual(low[2], raised[2])
        self.assertLess(raised[0], low[0])
        self.assertLess(raised[1], low[1])
        self.compare_brute(a, b)
        equal_a = book("A", 100, [position("X", 2, 10000, 9998, 10000)])
        equal_b = book("B", 100, [position("X", 2, 10000, 9998, 10000)])
        common = pairwise.analyze(equal_a, equal_b, "COMMON", False)
        self.assertEqual(common["min_delta_cents"], 0)
        self.assertEqual(common["max_delta_cents"], 0)
        self.assertEqual(common["zero_status"], "ATTAINABLE")
        self.compare_brute(equal_a, equal_b)

    def test_strict_sign_change_without_discrete_zero(self):
        a = book("A", Fraction(39997, 10000), [position("X", 1, 10000, 9998, 10000)])
        b = book("B", 0, [])
        self.compare_brute(a, b)
        for mode in ("COMMON", "INDEPENDENT"):
            result = pairwise.analyze(a, b, mode, False)
            self.assertTrue(result["strict_sign_change"])
            self.assertEqual(result["zero_status"], "NOT_ATTAINABLE")
            self.assertEqual(result["zero_proof"]["reason"], "NO_BITSET_INTERSECTION")
            self.assertEqual(result["zero_proof"]["target_gain_difference_cents"], 1)

    def test_exact_zero_nonintegral_and_repeated_weights(self):
        a = book("A", Fraction(150_000_001, 3), [position("X", 2, 10000, 9998, 10000), position("Y", 2, 10000, 9998, 10000)])
        b = book("B", Fraction(150_000_001, 3), [position("X", 1, 10000, 9998, 10000), position("Y", 1, 10000, 9998, 10000)])
        self.compare_brute(a, b)
        c = book("C", Fraction(1, 7), [])
        d = book("D", 0, [])
        result = pairwise.analyze(c, d, "INDEPENDENT", False)
        self.assertEqual(result["zero_proof"]["reason"], "NON_INTEGRAL_TARGET")
        self.compare_brute(c, d)

    def test_equal_with_positive_and_negative_shift(self):
        a = book("A", 0, [position("X", 2, 10000, 9998, 10000)])
        b = book("B", 0, [position("Y", 2, 10000, 9997, 10000)])
        base_delta = values(a, b, {}, {})[2]
        for target in (-1, 1):
            a["nav_cents"] = -Fraction(9997, 10000) * target - base_delta
            self.compare_brute(a, b)
            for mode in ("COMMON", "INDEPENDENT"):
                result = pairwise.analyze(a, b, mode, True)
                self.assertEqual(result["zero_status"], "ATTAINABLE")
                self.assertEqual(result["zero_proof"]["target_gain_difference_cents"], target)
                self.assertEqual(result["zero_proof"]["reason"], "INTERSECTION")

    def test_all_zero_gains_and_large_outside_target(self):
        a = book("A", 1000, [position("X", 3, 10000, 10000, 10000)])
        b = book("B", 1000, [position("X", 3, 10000, 10000, 10000)])
        self.compare_brute(a, b)
        self.assertEqual(pairwise.analyze(a, b, "INDEPENDENT", False)["zero_status"], "ATTAINABLE")
        a["nav_cents"] = Fraction(9997 * 10**35, 10000) + 9
        b = book("B", 0, [])
        result = pairwise.analyze(a, b, "INDEPENDENT", False)
        self.assertEqual(result["zero_proof"]["reason"], "OUTSIDE_REACHABLE_BOUNDS")
        self.assertEqual(result["zero_status"], "NOT_ATTAINABLE")
        self.compare_brute(a, b)

    def test_cap_touch_and_insufficient_depth(self):
        a = book("A", 100, [position("X", 1, 9997, 9989, 9990)])
        b = book("B", 100, [])
        self.compare_brute(a, b)
        result = pairwise.analyze(a, b, "COMMON", True)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["min_witness"]["loss_a_cents"], Fraction(9997, 1000))
        self.assertEqual(result["min_witness"]["loss_a_cents"], result["loss_limit_a_cents"])
        self.assertEqual(result["min_witness"]["depth"]["X"], 1)
        self.assertGreater(values(a, b, {"X": 0}, {})[0], result["loss_limit_a_cents"])
        self.assertEqual(result["relative_loss_b_status"], "UNDEFINED")
        a["positions"][0]["P"] = 9989
        self.compare_brute(a, b)
        result = pairwise.analyze(a, b, "COMMON", True)
        self.assertEqual(result["status"], "NO_FEASIBLE")
        self.assertIsNone(result["strict_sign_change"])

    def test_invalid_inputs(self):
        good = book("A", 0, [position("X", 1, 100, 99, 100)])
        invalids = [
            book("A", 0, [position("X", 1, 100, 100, 99)]),
            book("A", 0, [position("X", 0, 100, 99, 100)]),
            book("A", 0, [position("X", 1, 100, 99, 100), position("X", 1, 100, 99, 100)]),
        ]
        for invalid in invalids:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                pairwise.analyze(invalid, good, "COMMON", False)
        other_prices = book("B", 0, [position("X", 1, 101, 99, 100)])
        with self.assertRaises(ValueError):
            pairwise.analyze(good, other_prices, "COMMON", False)
        for mode, cap in (("OTHER", False), ("COMMON", 1)):
            with self.assertRaises(ValueError):
                pairwise.analyze(good, good, mode, cap)
        inexact = dict(good, nav_cents=0.1)
        with self.assertRaises(ValueError):
            pairwise.analyze(inexact, good, "COMMON", False)

    def test_resource_limit_and_interrupt_are_unknown(self):
        a = book("A", 100, [position("X", 3, 100, 50, 100)])
        b = book("B", 100, [])
        for override in ("budget", "memory", "interrupt"):
            if override == "budget":
                context = patch.object(pairwise, "MAX_REACHABILITY_BITS", 10)
            else:
                context = patch.object(pairwise, "_reachable", side_effect=MemoryError if override == "memory" else KeyboardInterrupt)
            with self.subTest(override=override), context:
                result = pairwise.analyze(a, b, "INDEPENDENT", False)
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertEqual(result["reason"], "INTERRUPTED" if override == "interrupt" else "RESOURCE_LIMIT")
                self.assertIsNone(result["min_delta_cents"])
                self.assertIsNone(result["max_delta_cents"])
                self.assertIsNone(result["strict_sign_change"])
                self.assertEqual(result["zero_status"], "NOT_DEFINED")


if __name__ == "__main__":
    unittest.main()
