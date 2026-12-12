"""Синтетические проверки H2, общего перечня и независимого допуска."""

import gzip
import json
import unittest
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from .. import run as a2
from .. import test_review_a2
from ..handoff import digest, read_json
from ..j2 import handoff
from ..j2 import review as j2_review
from ..j2 import run as j2_run
from ..j2 import selection as j2
from ..j2.traversal import SearchLimits
from ..planning import PASSED, Batch, Signal
from ..selection import FEE, Buy
from ..test_joint import artificial_archive
from . import run, study


class ForecastTests(unittest.TestCase):
    def test_limit_equality_and_price_weighting(self):
        buys = tuple(
            Buy(name, 10000, D(limit), 0, 1, 0)
            for name, limit in zip("ABC", ("100", "99.99", "110"), strict=True)
        )
        history = np.ones((23, len(buys)))
        law = np.array([[0, 0, 0], [0.21, 0.21, 0.21]])
        stats, boundary = study.forecast(history, law, buys)
        self.assertEqual(boundary["exact_equal_pairs"], 1)
        self.assertEqual(stats.probability, (0.5, 0, 1))
        first = (100.0, 100 * 1.21 ** (1 / 21))
        paths = []
        for i, j in product(range(2), repeat=2):
            x = first[i]
            y = (1 + law[i, 0]) * first[j]
            paths.append((x, y - x * (1 + float(FEE))))
        for i, buy in enumerate(buys):
            a = sum(x for x, _ in paths) / 4
            b = sum(x for x, _ in paths if x <= buy.limit) / 4
            full = sum(v for _, v in paths) / 4
            gated = sum(v for x, v in paths if x <= buy.limit) / 4
            for column, value in zip(
                ("a", "b", "F", "H", "J"),
                (a, b, full, b * full / a, gated),
                strict=True,
            ):
                self.assertAlmostEqual(getattr(stats, column)[i], value, places=12)
        self.assertNotEqual(stats.b[0], stats.probability[0] * stats.a[0])
        self.assertIsNone(study.moments_by_name("ABC", stats)["B"]["J_over_b"])
        self.assertEqual((stats.H[1], stats.J[1]), (0.0, 0.0))
        self.assertEqual((stats.H[2], stats.J[2]), (stats.F[2], stats.F[2]))

    def test_c2_control_coefficients(self):
        stats = study.moments(
            (Fraction(51, 101),) * 2,
            (Fraction(102, 101),) * 2,
            (Fraction(51, 101),) * 2,
            (0, Fraction(1, 8)),
            (0, Fraction(3, 32)),
        )
        self.assertEqual(stats.H, (0.0, 1 / 16))

    def test_mask_switch_tied_positive_and_empty(self):
        a = study.evaluate((1, 0), (0, 1), (2, -1))
        b = study.evaluate((1, 0), (0, 1), (1.5, -3))
        tied = study.evaluate((1, 0), (0, 1), (1, -1))
        empty = study.evaluate((1, 0), (0, 1), (-1, 1))
        self.assertEqual(
            [x["worst_mask_index"] for x in (a, b, tied, empty)], [1, 2, 1, 0]
        )
        self.assertEqual(
            [x["minimum_score"] for x in (a, b, tied, empty)], [1, 1.5, 1, -2]
        )


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.buys = tuple(
            Buy(key, 10000, D(105), 0, 1, int(key == "Z")) for key in "ABCZ"
        )
        self.cov = np.diag([0.01, 0.01, 0.01, 0.1])
        self.cash = D(150)
        self.stats = study.moments(
            (0.5, 0.875, 0.5, 1),
            (100,) * 4,
            (25, 80, 45, 100),
            (8, 5, 4, -50),
            (6, 2, 7, -50),
        )

    def test_three_distinct_winners_and_h_admission(self):
        rows = []
        receipt, winners, pairs = study.search(
            self.buys, self.cash, self.cov, self.stats, emit=rows.append
        )
        self.assertTrue(receipt["complete"])
        self.assertEqual(len(rows), receipt["enumerated_vectors"])
        self.assertEqual(receipt["variance_eligible"], 3)
        control = next(row for row in rows if row["lots"] == row["matched_lots"])
        self.assertEqual(
            control["purchases_by_mask"], control["matched_purchases_by_mask"]
        )
        self.assertEqual(control["scores"]["H"]["score_by_mask"], (0.0,) * 5)
        self.assertEqual(
            [winners[role]["lots"] for role in study.RULES],
            [(1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0)],
        )
        self.assertTrue(all(row["different_order"] for row in pairs.values()))
        self.assertEqual([row["l1_lots"] for row in pairs.values()], [2, 2, 2])
        self.assertTrue(
            all(winners[key]["matched_lots"] == (0, 0, 0, 1) for key in study.RULES)
        )
        self.assertEqual(
            [winners[key]["scores"][key]["minimum_score"] for key in study.RULES],
            [8, 4, 7],
        )

        archive = artificial_archive()
        names = tuple(buy.security_id for buy in self.buys)
        signal = Signal(
            a2.SECOND,
            archive.risk_seeds[a2.SECOND],
            {},
            dict.fromkeys(names, D(100)),
            D(100000),
            self.cash,
            D(".05"),
        )
        archive.designs[a2.SECOND] = (
            names,
            np.ones((23, len(names))),
            np.zeros((2, len(names))),
            self.cov,
            {},
            np.zeros((archive.config["selection_paths"], 2, len(names))),
            "h2-synthetic-fixed-design",
        )
        reference = Batch({}, (("Z", D(1), D(105)),), {"status": PASSED})
        packet = run.orders(winners["H"]["lots"], self.buys, ())
        with (
            localcontext() as money,
            patch.object(
                a2.GATE, "independent_assess", side_effect=test_review_a2.fixed_risk
            ) as independent,
        ):
            money.prec = 40
            outcome = run.admit_h(archive, signal, reference, packet, {"admitted": {}})
        self.assertEqual((outcome["source"], outcome["status"]), ("M05", "admitted"))
        self.assertEqual(outcome["order_sha256"], digest((("B", D(1), D(105)),)))
        self.assertTrue(outcome["audit"]["two_order_generators_match"])
        self.assertEqual(independent.call_count, 1)

    def test_common_stream_and_own_m_for_reserve_buckets(self):
        buys = (
            Buy("A", 5000, D(53), 0, 1, 1),
            Buy("B", 5000, D(53), 1, 1, 0),
            Buy("C", 5000, D(52), 0, 1, 0),
            Buy("D", 5000, D(52), 1, 1, 1),
        )
        stats = study.moments(
            (1,) * 4, (50,) * 4, (50,) * 4, (0, 2, 3, 0), (0, 2, 3, 0)
        )
        cash = D("106.0318")
        covariance = np.diag([2, 0, 0, 2])
        gated, forced, _ = study.forecast_models(stats)
        packages, baseline = j2.select(buys, cash, covariance, gated, forced)
        rows = []
        replayed, winners, _ = study.search(
            buys, cash, covariance, stats, emit=rows.append
        )
        self.assertEqual(replayed["canonical_sha256"], baseline["canonical_sha256"])
        self.assertEqual(replayed["paired_buckets"], 3)
        self.assertEqual(len(rows), 4)
        self.assertEqual(
            sorted(D(row["reserve_usd"]) for row in rows),
            [D("104.0312"), D("105.0315"), D("105.0315"), D("106.0318")],
        )
        self.assertEqual(winners["H"]["lots"], (0, 1, 1, 0))
        self.assertEqual(winners["H"]["matched_lots"], (1, 0, 0, 1))
        for role in ("F", "J"):
            self.assertEqual(winners[role]["lots"], packages[role])

    def test_cash_failure_and_complete_fallback_are_distinct(self):
        refused, winners, pairs = study.search(self.buys, D(100), self.cov, self.stats)
        self.assertEqual(refused["status"], "empty_feasible_set")
        self.assertIsNone(winners)
        self.assertIsNone(pairs)
        result, fallback, _ = study.search(
            self.buys, self.cash, np.zeros((4, 4)), self.stats
        )
        self.assertEqual(result["status"], "no_robust_candidate")
        self.assertTrue(
            all(row["status"] == "fallback_to_S" for row in fallback.values())
        )

    def test_incomplete_stream_has_no_h_or_comparison(self):
        for limits in (SearchLimits(work=1), SearchLimits(vectors=1)):
            with self.subTest(limits=limits):
                result, winners, pairs = study.search(
                    self.buys, self.cash, self.cov, self.stats, limits=limits
                )
                self.assertEqual(result["status"], "incomplete")
                self.assertFalse(result["complete"])
                self.assertIsNone(winners)
                self.assertIsNone(pairs)


class BindingTests(unittest.TestCase):
    def test_new_review_and_no_feed_and_no_partial_output(self):
        with TemporaryDirectory(prefix="p37-h2-") as directory:
            scratch = Path(directory)
            frozen, proof = scratch / "freeze", scratch / "review.json"
            core = {"commit": "synthetic-h2", "sha256": {}}
            with patch.object(handoff, "code_identity", return_value=core):
                j2_run.execute(frozen)
                proof.write_bytes(
                    handoff.payload(j2_review.reproduce_synthetic(frozen, core))
                )
            attempt = read_json(frozen / "attempt.json")["id"]
            identity = {"j2": core, "h2_files_sha256": {}}
            output = scratch / "h2"
            output.mkdir()
            with (
                j2_run.synthetic_dependencies(),
                localcontext() as money,
                patch.object(
                    a2, "archive_feed", side_effect=AssertionError("H2 запросил ленту")
                ),
                patch.object(
                    a2.GATE, "independent_assess", side_effect=test_review_a2.fixed_risk
                ),
            ):
                money.prec = 40
                result = run.calculate_synthetic(
                    frozen, proof, attempt, identity, output
                )
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["parity"]["status"], "matched")
            self.assertEqual(result["H_admission"]["source"], "J2")
            self.assertEqual(result["H_admission"]["status"], "admitted")
            with gzip.open(output / "h2-masks.jsonl.gz", "rt") as stream:
                self.assertEqual(
                    sum(bool(json.loads(line)) for line in stream),
                    result["masks"]["rows"],
                )

            old = scratch / "old-review.json"
            wrong_kind = {
                **read_json(proof),
                "kind": "p37-a2-independent-recalculation",
            }
            old.write_bytes(handoff.payload(wrong_kind))
            bad = scratch / "blocked"
            bad.mkdir()
            with patch.object(
                run.review,
                "load_signal",
                side_effect=AssertionError("Открыт непроверенный сигнал"),
            ):
                with self.assertRaises((ValueError, KeyError)):
                    run.calculate_synthetic(frozen, old, attempt, identity, bad)
                (frozen / "second-window.npy").unlink()
                with self.assertRaises((ValueError, OSError)):
                    run.calculate_synthetic(frozen, proof, attempt, identity, bad)
            self.assertEqual(list(bad.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
