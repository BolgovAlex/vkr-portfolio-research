"""Авторские проверки общего ценового сдвига, входов и конечных разностей"""

from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from adapter import analyze
from inputs import prepare
from run import SOURCE_FILES, read_sources
from stress import PAIRS, execution_groups, keywise_results, uniform_results


def order(model, fill, limit, *, quantity=None, security="A"):
    sent = fill if quantity is None else quantity
    return {
        "model": model,
        "signal": "2019-12-31",
        "execution": "2020-01-02",
        "security_id": security,
        "held": str(max(-sent, 0)),
        "sent": str(sent),
        "filled": str(fill),
        "limit_cents": str(limit),
        "close_cents": "1000",
        "fee_micro": str(3000 * abs(fill)),
        "release": "2020-01-06" if fill < 0 else "",
        "required_exit": "False",
    }


def snapshot(model, session, initial, fill):
    turnover = abs(fill) * 10_000_000
    fee = abs(fill) * 3000
    nav = 1_000_000_000 - (0 if initial else fee)
    stock = turnover if (fill < 0 and initial) or (fill > 0 and not initial) else 0
    pending = turnover - fee if fill < 0 and not initial else 0
    return {
        "model": model,
        "date": session,
        "cash_micro": str(nav - stock - pending),
        "stock_micro": str(stock),
        "pending_micro": str(pending),
        "rights_micro": "0",
        "nav_micro": str(nav),
        "price_micro": "" if initial else "0",
        "earned_micro": "" if initial else "0",
        "paid_micro": "" if initial else "0",
        "cost_micro": "" if initial else str(fee),
        "turnover_micro": "" if initial else str(turnover),
    }


def synthetic_sources():
    positions = {"B": 10, "H": 4, "M": -2}
    orders = [
        order("B", 10, 1005), order("H", 4, 1010), order("M", -2, 995),
        order("B", 0, 990, quantity=1, security="Z"),
    ]
    snapshots = []
    batches = []
    for model, fill in positions.items():
        snapshots.extend([
            snapshot(model, "2019-12-31", True, fill),
            snapshot(model, "2020-01-02", False, fill),
        ])
        batches.append({
            "model": model,
            "signal": "2019-12-31",
            "execution": "2020-01-02",
            "reserve_micro": "0",
            "lines": "2" if model == "B" else "1",
        })
    return orders, snapshots, batches


class StressTests(TestCase):
    def setUp(self):
        self.prepared = prepare(*synthetic_sources())
        self.groups = execution_groups(self.prepared["orders"])
        self.initial = self.prepared["initial_nav"]
        self.final = self.prepared["end_nav"]

    def test_stricter_book_limit_and_signed_commissions(self):
        buy = self.groups["2020-01-02/A/buy"]
        sell = self.groups["2020-01-02/A/sell"]
        self.assertEqual(len(self.groups), 2)
        self.assertEqual(buy["cap_bp"], 50)
        self.assertEqual(len(buy["orders"]), 2)
        self.assertEqual(buy["fee_micro_per_bp"]["B"], 3)
        self.assertEqual(sell["fee_micro_per_bp"]["M"], Fraction(-3, 5))
        result = uniform_results(self.groups, self.initial, self.final, (50, Fraction(501, 10)))
        costs = {(row["shift_bp"], row["model"]): row for row in result["uniform_costs.csv"]}
        self.assertEqual(costs[50, "B"]["price_cost_micro"], 500_000)
        self.assertEqual(costs[50, "B"]["net_cost_micro"], 500_150)
        self.assertEqual(costs[50, "B"]["net_cost_pct_initial"], Fraction(10003, 200000))
        self.assertEqual(costs[50, "M"]["net_cost_micro"], 99_970)

        gaps = {(row["shift_bp"], row["pair"]): row for row in result["uniform_gaps.csv"]}
        self.assertEqual(gaps[50, "B-M"]["fixed_gap_micro"], -424_180)
        above = gaps[Fraction(501, 10), "B-M"]
        self.assertEqual(above["price_status"], "LIMIT_FAIL")
        self.assertEqual(above["fixed_gap_status"], "UNKNOWN")
        self.assertIsNone(above["fixed_gap_micro"])

    def test_keywise_extrema_achieved_by_box_vertices(self):
        table = keywise_results(self.groups, self.initial, self.final, (100,))
        gaps = {row["pair"]: row for row in table["keywise_bounds.csv"]}
        explicit = [
            self.final["B"] - self.final["M"] - buy + sell
            for buy in (0, 500_150)
            for sell in (0, 99_970)
        ]
        self.assertEqual(gaps["B-M"]["min_gap_micro"], min(explicit))
        self.assertEqual(gaps["B-M"]["max_gap_micro"], max(explicit))
        self.assertEqual(gaps["B-H"]["cash_status"], "UNKNOWN")

    def test_refused_order_stays_refused_and_negative_advantage_is_supported(self):
        result = analyze(*synthetic_sources())
        refused = next(row for row in result["rows"]["orders.csv"] if row["base_status"] == "REFUSED")
        self.assertEqual(refused["status_at_100bp"], "ORIGINAL_REFUSAL")
        self.assertEqual(result["summary"]["frontiers"]["B-M"]["leading_model"], "M")
        self.assertEqual(result["summary"]["frontiers"]["B-M"]["frontier_status"], "CROSS")

    def test_input_rejects_mismatched_closes_before_calculating(self):
        orders, accounts, batches = synthetic_sources()
        orders[1]["close_cents"] = "999"
        with self.assertRaisesRegex(ValueError, "Разные закрытия"):
            prepare(orders, accounts, batches)

    def test_input_rejects_duplicate_and_unreconciled_fee(self):
        orders, accounts, batches = synthetic_sources()
        with self.assertRaisesRegex(ValueError, "Повтор заявки"):
            prepare(orders + [orders[0]], accounts, batches)
        orders[0]["fee_micro"] = "30001"
        with self.assertRaisesRegex(ValueError, "Комиссия расходится"):
            prepare(orders, accounts, batches)


class PinnedSourceTests(TestCase):
    def test_saved_panel_and_exact_switches(self):
        repo = Path(__file__).resolve().parents[5]
        tables, metadata = read_sources(repo)
        result = analyze(*(tables[name] for name in SOURCE_FILES))
        rows = result["rows"]
        summary = result["summary"]
        self.assertEqual(len(metadata["tables"]), 3)
        self.assertEqual(summary["order_limits"]["filled"], 409)
        self.assertEqual(summary["order_limits"]["refused"], 22)
        self.assertEqual(summary["filled_key_count"], 215)
        self.assertEqual(summary["uniform_limit_bp"], Fraction(264000, 4051))
        boundaries = (Fraction(101198335875, 1527077666), Fraction(38331033440000, 629659748951),
                      Fraction(1278811835000, 16937128049))
        for (left, right), radius, whole in zip(PAIRS, boundaries, (67, 61, 76)):
            pair = f"{left}-{right}"
            with self.subTest(pair=pair):
                frontier = summary["frontiers"][pair]
                self.assertEqual(frontier["touch_bp"], radius)
                self.assertEqual(frontier["first_whole_radius_cross_bp"], whole)
                witnesses = {item["witness"]: item for item in rows["frontier_witnesses.csv"]
                             if item["pair"] == pair}
                self.assertEqual(witnesses["TOUCH"]["signed_gap_after_micro"], 0)
                self.assertLess(witnesses["FIRST_WHOLE_RADIUS_CROSS"]["signed_gap_after_micro"], 0)
                for name, witness in witnesses.items():
                    months = [item for item in rows["frontier_months.csv"]
                              if item["pair"] == pair and item["witness"] == name]
                    self.assertEqual(len(months), 12)
                    self.assertEqual(
                        sum(item["reduction_of_initial_advantage_micro"] for item in months),
                        witness["reduction_of_initial_advantage_micro"],
                    )

    def test_witness_prices_and_expenses_against_original_orders(self):
        repo = Path(__file__).resolve().parents[5]
        tables, _ = read_sources(repo)
        result = analyze(*(tables[name] for name in SOURCE_FILES))
        by_key = {}
        for order_row in tables["orders.csv"]:
            fill = int(order_row["filled"])
            if not fill:
                continue
            side = "buy" if fill > 0 else "sell"
            key = f"{order_row['execution']}/{order_row['security_id']}/{side}"
            by_key.setdefault(key, []).append(order_row)

        for evidence in result["rows"]["frontier_keys.csv"]:
            price_effect = fee_effect = 0
            left, right = evidence["pair"].split("-")
            price = evidence["stress_price_cents"]
            for original in by_key[evidence["key"]]:
                fill = int(original["filled"])
                close = int(original["close_cents"])
                limit = int(original["limit_cents"])
                if fill > 0:
                    self.assertLessEqual(price, limit)
                else:
                    self.assertGreaterEqual(price, limit)
                weight = int(original["model"] == left) - int(original["model"] == right)
                p_delta = price - close
                price_effect += weight * p_delta * fill * 10_000
                fee_effect += weight * (p_delta * abs(fill) * 3)
            self.assertEqual(evidence["price_difference_micro"], price_effect)
            self.assertEqual(evidence["fee_difference_micro"], fee_effect)
