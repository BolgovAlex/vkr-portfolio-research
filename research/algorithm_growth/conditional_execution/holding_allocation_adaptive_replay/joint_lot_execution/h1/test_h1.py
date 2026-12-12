"""Искусственные проверки H1 без доступа к архиву и исполнению."""

import gzip
import json
import unittest
from decimal import Decimal as D
from decimal import localcontext
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from .. import handoff, review, test_review_a2
from .. import run as a2
from ..selection import FEE, Buy, SearchLimits
from . import run, study


class ForecastTests(unittest.TestCase):
    def test_limit_equality_and_two_independent_blocks(self):
        buys = tuple(
            Buy(name, 10000, D(limit), 0, 1, 0)
            for name, limit in zip("ABC", ("100", "99.99", "110"), strict=True)
        )
        history = np.ones((23, len(buys)))
        law = np.array([[0, 0, 0], [0.21, 0.21, 0.21]])
        stats, boundary = study.forecast(history, law, buys)
        self.assertEqual(boundary["exact_equal_pairs"], 1)
        self.assertEqual(stats.probability, (0.5, 0, 1))
        low, high = 100.0, 100 * 1.21 ** (1 / 21)
        paths = []
        for i, j in product(range(2), repeat=2):
            x = (low, high)[i]
            y = (1 + law[i, 0]) * (low, high)[j]
            paths.append((x, y - x * (1 + float(FEE))))
        for i, buy in enumerate(buys):
            a = sum(x for x, _ in paths) / 4
            b = sum(x for x, _ in paths if x <= buy.limit) / 4
            full = sum(v for _, v in paths) / 4
            gated = sum(v for x, v in paths if x <= buy.limit) / 4
            expected = (a, b, full, b * full / a, gated)
            for column, value in zip(("a", "b", "F", "H", "J"), expected, strict=True):
                self.assertAlmostEqual(getattr(stats, column)[i], value, places=12)
        self.assertNotEqual(stats.b[0], stats.probability[0] * stats.a[0])
        self.assertIsNone(study.moments_by_name("ABC", stats)["B"]["J_over_b"])
        self.assertEqual(stats.H[2], stats.F[2])
        self.assertEqual(stats.J[2], stats.F[2])
        a = 23.796462709189136
        f = 10.884584505919037
        complete = study.moments((1,), (a,), (a,), (f,), (f,))
        self.assertEqual(complete.H, complete.F)

    def test_change_of_worst_mask_and_tie(self):
        full = study.evaluate((1, 0), (0, 1), (4.2, -2.1))
        hybrid = study.evaluate((1, 0), (0, 1), (2, -1))
        joint = study.evaluate((1, 0), (0, 1), (1.5, -3))
        self.assertEqual(
            [x["worst_mask_index"] for x in (full, hybrid, joint)], [1, 1, 2]
        )
        self.assertAlmostEqual(joint["minimum_score"] - hybrid["minimum_score"], 0.5)
        self.assertEqual(study.evaluate((1, 0), (0, 1), (1, -1))["worst_mask_index"], 1)
        self.assertEqual(study.evaluate((1, 0), (0, 1), (-1, 1))["worst_mask_index"], 0)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.buys = tuple(
            Buy(key, 10000, D(105), 0, 1, int(key == "Z")) for key in "ABZ"
        )
        self.cov = np.diag([0.01, 0.01, 0.1])
        self.stats = study.moments(
            (0.5, 0.7, 1), (100, 100, 100), (25, 60, 100), (8, 5, -50), (6, 2, -50)
        )

    def test_one_search_changes_both_winners(self):
        rows = []
        result = study.search(self.buys, D(150), self.cov, self.stats, rows.append)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(
            [row["lots"] for row in rows], [(0, 0, 1), (0, 1, 0), (1, 0, 0)]
        )
        self.assertEqual(result["variance_eligible"], 2)
        self.assertEqual(
            [result["winners"][role]["lots"] for role in study.RULES],
            [(1, 0, 0), (0, 1, 0), (1, 0, 0)],
        )
        self.assertEqual(
            [result["pairs"][tag]["different_order"] for tag in ("F-H", "H-J", "F-J")],
            [True, True, False],
        )
        self.assertEqual(result["pairs"]["F-H"]["l1_lots"], 2)
        self.assertAlmostEqual(result["pairs"]["F-H"]["reselection_usd"], 1.0)
        for row in rows:
            self.assertEqual(row["matched_lots"], (0, 0, 1))
            if row["status"] == "variance_eligible":
                self.assertIn("matched_purchases_by_mask", row)
                self.assertEqual(len(row["scores"]["H"]["score_by_mask"]), 4)

    def test_fallback_is_distinct_from_incomplete_and_cash_failure(self):
        empty = []
        result = study.search(
            self.buys, D(150), np.zeros((3, 3)), self.stats, empty.append
        )
        self.assertEqual(result["variance_rejected"], 2)
        self.assertEqual(
            [result["winners"][rule]["status"] for rule in study.RULES],
            ["fallback_to_S"] * 3,
        )
        for cash, limits, status in (
            (D(100), SearchLimits(), "empty_feasible_set"),
            (D(150), SearchLimits(nodes=1), "incomplete"),
        ):
            result = study.search(
                self.buys, cash, self.cov, self.stats, empty.append, limits=limits
            )
            self.assertEqual(result["status"], status)
            self.assertIsNone(result["pairs"])
        zero = study.search(
            (), D(0), np.empty((0, 0)), study.moments((), (), (), (), ()), empty.append
        )
        self.assertEqual(zero["reason"], "zero_reference_buys")

    def test_exact_reserve_groups_and_nearest_control(self):
        buys = (
            Buy("A", 5000, D(53), 0, 1, 1),
            Buy("B", 5000, D(52), 0, 1, 0),
            Buy("C", 5000, D(53), 1, 1, 0),
            Buy("D", 5000, D(52), 1, 1, 1),
        )
        rows = []
        stats = study.moments(
            (1,) * 4, (50,) * 4, (50,) * 4, (1, 2, 3, 4), (1, 2, 3, 4)
        )
        result = study.search(buys, D(200), np.eye(4), stats, rows.append)
        self.assertEqual(result["paired_buckets"], 3)
        self.assertEqual(
            [row["reserve_usd"] for row in rows],
            [D("104.0312"), D("105.0315"), D("105.0315"), D("106.0318")],
        )
        self.assertEqual(rows[1]["matched_lots"], (1, 0, 0, 1))
        self.assertEqual(rows[2]["matched_lots"], (1, 0, 0, 1))


class FrozenTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_review_a2.IndependentGateCheck()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.frozen, self.proof = self.fixture.frozen, self.fixture.reviewed
        self.attempt = handoff.read_json(self.frozen / "attempt.json")
        self.out = self.fixture.path("h1")
        self.out.mkdir()

    def test_a3_parity_and_reuse_of_verified_s(self):
        with (
            self.fixture.artificial_dependencies(),
            patch.object(
                a2, "archive_feed", side_effect=AssertionError("H1 запросил ленту")
            ),
            patch.object(a2.GATE, "independent_assess", test_review_a2.fixed_risk),
            localcontext() as money,
        ):
            money.prec = 40
            result = run.calculate(
                self.frozen,
                self.proof,
                self.attempt["id"],
                self.attempt["code"],
                self.out,
            )
        self.assertEqual(result["a3_parity"]["status"], "matched")
        self.assertEqual(result["H_admission"]["source"], "A3")
        self.assertEqual(result["H_admission"]["status"], "admitted")
        self.assertFalse(
            any(row["different_order"] for row in result["pairs"].values())
        )
        path = self.out / "vectors.jsonl.gz"
        with gzip.open(path, "rt") as stream:
            rows = [json.loads(line) for line in stream]
        self.assertEqual(len(rows), result["feasible_vectors"])

    def test_distinct_h_uses_both_generators_and_m05(self):
        common = handoff.read_json(self.frozen / "common-book.json")
        submission = handoff.read_json(self.frozen / "second-decision.json")
        with (
            self.fixture.artificial_dependencies(),
            patch.object(a2.GATE, "independent_assess", test_review_a2.fixed_risk),
            localcontext() as money,
        ):
            money.prec = 40
            archive, signal = review.load_signal(self.frozen, submission, common)
            _, reference = archive.standard(signal, first=False)
            packet = reference.orders[1:]
            admitted = run.admit_h(archive, signal, reference, packet, {"admitted": {}})
        self.assertEqual((admitted["source"], admitted["status"]), ("M05", "admitted"))
        self.assertTrue(admitted["audit"]["two_order_generators_match"])
        self.assertEqual(admitted["order_sha256"], handoff.digest(packet))

    def test_missing_freeze_blocks_before_proof_or_market(self):
        with TemporaryDirectory() as tmp:
            pending = Path(tmp)
            handoff.write_receipt(
                pending,
                "result",
                {"status": "blocked_selection", "blocker": "node_limit"},
            )
            with self.assertRaisesRegex(ValueError, "blocked_selection/node_limit"):
                run.calculate(
                    pending, pending / "absent-review.json", "unused", {}, self.out
                )


if __name__ == "__main__":
    unittest.main()
