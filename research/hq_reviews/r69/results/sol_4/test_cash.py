"""Авторские проверки сроков, границ и свидетелей кассы Sol 4"""

import csv
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from cash import cash_analysis


D0 = "2019-12-31"
D1 = "2020-01-02"
D2 = "2020-01-03"
D3 = "2020-01-06"
D4 = "2020-01-07"
D5 = "2020-01-08"


def order(signal, execution, security, sent, filled, close, limit, release=""):
    return {
        "model": "B", "signal": signal, "execution": execution, "security_id": security,
        "sent": sent, "filled": filled, "close_cents": close, "limit_cents": limit,
        "fee_micro": abs(filled) * close * 3, "release": release,
    }


def snapshot(date: str, cash: int, paid: int | str = 0):
    return {"model": "B", "date": date, "cash_micro": cash, "paid_micro": paid}


def batch(signal, execution, reserve=0, lines=0):
    return {"model": "B", "signal": signal, "execution": execution, "reserve_micro": reserve, "lines": lines}


def row_at(result, signal):
    return next(row for row in result["rows"]["cash_frontier.csv"] if row["signal"] == signal)


def pinned_analysis():
    base = Path(__file__).resolve().parents[5] / "research/hq_reviews/r68/shared"
    source = []
    for name in ("orders", "batches", "accounts"):
        with (base / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
            source.append(list(csv.DictReader(stream)))
    return cash_analysis(*source)


class CashTests(TestCase):
    def test_sale_counts_starting_on_release_and_decreases_fee(self):
        orders = [
            order(D0, D1, "X", 1, 1, 1000, 1001),
            order(D1, D2, "X", -1, -1, 1000, 999, release=D4),
        ]
        batches = [batch(D0, D1, 10_013_003, 1), batch(D1, D2, lines=1), batch(D2, D3), batch(D4, D5)]
        accounts = [
            snapshot(D0, 30_000_000, ""), snapshot(D1, 19_997_000), snapshot(D2, 19_997_000),
            snapshot(D3, 19_997_000), snapshot(D4, 29_994_000), snapshot(D5, 29_994_000),
        ]
        result = cash_analysis(orders, batches, accounts)
        before = row_at(result, D2)
        release = row_at(result, D4)
        self.assertEqual((before["released_sale_count"], before["unreleased_sale_count"]), (0, 1))
        self.assertEqual(before["net_cost_micro_per_bp"], Fraction(10_003, 10))
        self.assertEqual((release["released_sale_count"], release["unreleased_sale_count"]), (1, 0))
        self.assertEqual(release["net_cost_micro_per_bp"], 2000)
        self.assertEqual(release["fee_delta_micro_per_bp"], 0)

    def test_common_key_cap_can_prevent_cash_failure_in_full_radius_range(self):
        orders = [
            order(D0, D1, "X", 1, 1, 1000, 1001),
            order(D1, D2, "Y", 1, 0, 1001, 1000),
        ]
        batches = [batch(D0, D1, 10_013_003, 1), batch(D1, D2, 10_003_000, 1)]
        accounts = [snapshot(D0, 20_036_000, ""), snapshot(D1, 10_033_000), snapshot(D2, 10_033_000)]
        result = cash_analysis(orders, batches, accounts)
        summary = result["summary"]
        self.assertEqual(summary["uniform_joint_cap_bp"], 10)
        self.assertEqual(summary["uniform_cash_cap_bp"], Fraction(300000, 10003))
        self.assertEqual(summary["uniform_counterexample_bp"], 11)
        self.assertIsNone(summary["keywise_cash_cap_bp"])
        self.assertIsNone(summary["keywise_counterexample_bp"])
        self.assertEqual(summary["keywise_joint_cap_bp"], 100)
        self.assertEqual(row_at(result, D1)["keywise_slack_at_100bp_micro"], 19_997)
        uniform_counter = next(
            row for row in result["rows"]["cash_witnesses.csv"] if row["scenario"] == "UNIFORM_COUNTEREXAMPLE"
        )
        self.assertEqual(uniform_counter["price_status"], "LIMIT_FAIL")
        self.assertEqual(uniform_counter["reserve_status"], "ALGEBRA_ONLY")

    def test_report_rejects_mismatched_archived_cash_and_reserve(self):
        orders = [order(D0, D1, "X", 1, 1, 1000, 1000)]
        accounts = [snapshot(D0, 20_000_000, ""), snapshot(D1, 10_000_000)]
        with self.assertRaisesRegex(ValueError, "Касса не сходится"):
            cash_analysis(orders, [batch(D0, D1, 10_003_000, 1)], accounts)
        accounts[1]["cash_micro"] -= 3000
        with self.assertRaisesRegex(ValueError, "Номинальный резерв"):
            cash_analysis(orders, [batch(D0, D1, 10_000_000, 1)], accounts)

    def test_zero_gap_is_eligible_even_at_cap(self):
        orders = [order(D0, D1, "X", 1, 1, 1000, 1000)]
        accounts = [snapshot(D0, 10_003_000, ""), snapshot(D1, 0)]
        result = cash_analysis(orders, [batch(D0, D1, 10_003_000, 1)], accounts)
        self.assertEqual(result["summary"]["uniform_joint_cap_bp"], 0)
        self.assertEqual(result["summary"]["keywise_joint_cap_bp"], 100)
        self.assertIsNone(result["summary"]["keywise_cash_cap_bp"])
        self.assertEqual(result["summary"]["at_base_status"], "ELIGIBLE")


class PinnedCashTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = pinned_analysis()

    def test_first_joint_boundary_and_exact_counterexample(self):
        summary = self.result["summary"]
        self.assertEqual((summary["signal_reserves"], summary["validated_cash_transitions"]), (36, 756))
        self.assertEqual((summary["executed_orders"], summary["executed_keys"]), (409, 215))
        self.assertEqual(summary["uniform_price_cap_bp"], Fraction(264000, 4051))
        exact = Fraction(791747480000, 198637547351)
        self.assertEqual(summary["uniform_joint_cap_bp"], exact)
        self.assertEqual(summary["keywise_joint_cap_bp"], exact)
        self.assertEqual(summary["uniform_counterexample_bp"], 4)
        self.assertEqual(summary["keywise_counterexample_bp"], 4)

        frontier = self.result["rows"]["cash_frontier.csv"]
        for family in ("uniform", "keywise"):
            deficit = [row for row in frontier if row[f"{family}_slack_at_counterexample_micro"] < 0]
            self.assertEqual([(row["model"], row["signal"]) for row in deficit], [("B", "2020-11-30")])
            self.assertEqual(deficit[0][f"{family}_slack_at_counterexample_micro"], Fraction(-700677351, 625))
            self.assertEqual(deficit[0]["base_slack_micro"], 316698992)

    def test_envelope_equals_smallest_reported_capacity_throughout_each_segment(self):
        envelope = self.result["rows"]["cash_worst_envelope.csv"]
        segments = self.result["rows"]["cash_segments.csv"]
        self.assertEqual(envelope[0]["radius_lo_bp"], 0)
        self.assertEqual(envelope[-1]["radius_hi_bp"], 100)
        for row in envelope:
            low, high = row["radius_lo_bp"], row["radius_hi_bp"]
            for point in (low, (low + high) / 2, high):
                from_all = min(
                    segment["worst_slack_lo_micro"]
                    - (point - segment["radius_lo_bp"]) * segment["loss_slope_micro_per_bp"]
                    for segment in segments if segment["radius_lo_bp"] <= point <= segment["radius_hi_bp"]
                )
                from_envelope = row["min_slack_at_lo_micro"] - (point - low) * row["loss_slope_micro_per_bp"]
                self.assertEqual(from_envelope, from_all)

    def test_witness_sell_release_and_common_vector_reconstruct_every_gap(self):
        rows = self.result["rows"]
        vector = {
            (row["scenario"], row["execution"], row["security_id"], row["side"]): row
            for row in rows["cash_witness_keys.csv"]
        }
        for book in rows["cash_witnesses.csv"]:
            identity = ("scenario", "model", "signal")
            trades = [
                trade for trade in rows["cash_witness_orders.csv"]
                if all(trade[field] == book[field] for field in identity)
            ]
            self.assertEqual(
                book["base_slack_micro"] - sum(trade["net_cost_micro"] for trade in trades),
                book["remaining_slack_micro"],
            )
            for trade in trades:
                key = (trade["scenario"], trade["trade_execution"], trade["security_id"], trade["side"])
                self.assertEqual(trade["shift_bp"], vector[key]["shift_bp"])
                if trade["side"] == "BUY":
                    self.assertLessEqual(trade["altered_price_cents"], trade["limit_cents"])
                else:
                    self.assertGreaterEqual(trade["altered_price_cents"], trade["limit_cents"])
                if trade["available_from"] > book["signal"]:
                    self.assertEqual(trade["net_cost_micro"], 0)
