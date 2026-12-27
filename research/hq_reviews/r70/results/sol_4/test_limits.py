"""Авторские проверки архивной связи и точных ценовых границ"""

from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from archive_execution import join_orders, read_fills, read_packets
from limit_stats import analyze_limits, binding_orders, scope_statistics, weight_years
from run import prepare_pinned_archive, read_inputs


def order(model, issue, quantity="3", limit="22", ordinal="0"):
    return {"year": "2020", "model": model, "date": "2019-12-31", "ordinal": ordinal,
            "security_id": issue, "field_2": quantity, "field_3": limit}


def fill(model, issue, quantity="3", price="20", fee="0.018"):
    return {"year": "2020", "model": model, "date": "2020-01-02", "security_id": issue,
            "field_3": quantity, "field_4": price, "field_5": fee}


def isolated_panel():
    days = ("2019-12-31", "2020-01-02")
    calendar = {(2020, model): days for model in ("B", "H")}
    packets = [{"year": "2020", "model": model, "date": days[0], "lines": count}
               for model, count in (("B", "2"), ("H", "1"))]
    orders = [order("H", "SYN.1"), order("B", "SYN.1", "5"), order("B", "SYN.2", ordinal="1")]
    return orders, read_packets(packets, calendar)


def reported_fill(side, price, limit, distance, nominal):
    return {"year": 2020, "model": "H", "signal": "2019-12-31", "execution": "2020-01-02",
            "security_id": f"SYN.{side}", "side": side, "filled": 1 if side == "BUY" else -1,
            "model_price_usd": Fraction(price), "limit_usd": Fraction(limit), "headroom_bp": Fraction(distance),
            "nominal_usd": Fraction(nominal), "reference_status": "OWN_MODEL_EXECUTION_PRICE"}


class ArchiveLinkTests(TestCase):
    def test_other_book_price_is_context_and_missing_prices_stay_blank(self):
        orders, packets = isolated_panel()
        known, context = read_fills([fill("H", "SYN.1")])
        rows = join_orders(orders, packets, known, context)
        actual = next(row for row in rows if row["model"] == "H")
        self.assertEqual(actual["headroom_bp"], 1000)
        self.assertEqual(actual["fee_usd"], Fraction(18, 1000))
        without_fill = {row["security_id"]: row for row in rows if row["model"] == "B"}
        self.assertEqual(without_fill["SYN.1"]["reference_status"], "OTHER_BOOK_CONTEXT_ONLY")
        self.assertEqual(without_fill["SYN.1"]["other_book_context"], "H")
        self.assertEqual(without_fill["SYN.2"]["reference_status"], "NO_PRICE_REFERENCE")
        for row in without_fill.values():
            self.assertIsNone(row["filled"])
            self.assertIsNone(row["model_price_usd"])
            self.assertIsNone(row["headroom_bp"])
            self.assertIsNone(row["fee_usd"])
            self.assertEqual(row["outcome"], "UNKNOWN")
            self.assertEqual(row["nonexecution_reason"], "UNKNOWN")

    def test_duplicate_orphan_and_wrong_fee_stop_reconstruction(self):
        orders, packets = isolated_panel()
        source = fill("H", "SYN.1")
        with self.assertRaisesRegex(ValueError, "повторная строка"):
            read_fills([source, source])
        with self.assertRaisesRegex(ValueError, "Комиссия"):
            read_fills([fill("H", "SYN.1", fee="0.017")])
        indexed, context = read_fills([source, fill("H", "SYN.9")])
        with self.assertRaisesRegex(ValueError, "нет исходной заявки"):
            join_orders(orders, packets, indexed, context)


class LimitTests(TestCase):
    def test_buys_and_sales_touch_exact_limits_with_the_same_adverse_shift(self):
        trades = [reported_fill("BUY", 100, 101, 100, 100),
                  reported_fill("SELL", 100, 99, 100, 100)]
        boundary, cases = binding_orders(trades)
        self.assertEqual(boundary, 100)
        self.assertEqual([row["price_at_boundary_usd"] for row in cases], [101, 99])
        self.assertEqual({row["price_condition_at_boundary"] for row in cases}, {"ELIGIBLE"})
        self.assertEqual({row["actual_execution"] for row in cases}, {"UNKNOWN"})

    def test_limit_band_retains_equality_and_uses_executed_notional(self):
        near = reported_fill("BUY", 100, "100.01", 1, 900)
        far = reported_fill("SELL", 100, 98, 200, 100)
        no_fill = {"filled": None, "reference_status": "OTHER_BOOK_CONTEXT_ONLY"}
        first = scope_statistics([far, near, no_fill])[0]
        self.assertEqual(first["threshold_bp"], 1)
        self.assertEqual(first["near_recorded_fills"], 1)
        self.assertEqual(first["known_executed_nominal_usd"], 1000)
        self.assertEqual(first["near_share_of_fills"], Fraction(1, 2))
        self.assertEqual(first["near_share_of_filled_nominal"], Fraction(9, 10))
        self.assertEqual(first["near_nominal_share_without_largest_near_trade"], 0)
        self.assertEqual(first["median_headroom_bp"], Fraction(201, 2))
        empty = scope_statistics([no_fill])[0]
        self.assertIsNone(empty["near_share_of_filled_nominal"])
        self.assertIsNone(empty["min_headroom_bp"])

    def test_equal_year_weights_are_separate_from_pooled_nominal_weights(self):
        near = reported_fill("BUY", 100, "100.01", 1, 10)
        far = reported_fill("BUY", 100, 102, 200, 990)
        stats = [
            {"year": year, "model": "H", "side": "BUY", **scope_statistics([trade])[0]}
            for year, trade in ((2020, near), (2021, far))
        ]
        row, = weight_years(stats)
        self.assertEqual(row["equal_start_near_nominal_share"], Fraction(1, 2))
        self.assertEqual(row["pooled_near_nominal_share"], Fraction(1, 100))
        self.assertEqual(row["start_nominal_weights"], "2020=1/100|2021=99/100")


class PinnedLimitsTests(TestCase):
    def test_three_separate_years_and_exact_touch(self):
        root = Path(__file__).resolve().parents[5]
        tables, metadata = read_inputs(root)
        rows, dates, nav = prepare_pinned_archive(tables)
        result = analyze_limits(rows, nav, dates)
        summary = result["summary"]
        self.assertEqual(len(metadata["archived_source_metadata"]), 3)
        self.assertEqual(len(rows), 1412)
        self.assertEqual(sum(row["filled"] is not None for row in rows), 1387)
        self.assertEqual(len(dates), 9)
        expected = {
            "2019": Fraction(1117500, 5639),
            "2020": Fraction(264000, 4051),
            "2021": Fraction(1060000, 6011),
        }
        for year, threshold in expected.items():
            with self.subTest(year=year):
                self.assertEqual(summary[year]["first_common_boundary_bp"], threshold)
        self.assertEqual(summary["2020"]["last_date"], "2020-12-31")
        self.assertEqual(summary["2020"]["unmatched_with_other_book_context"], 2)
        self.assertEqual(len(result["rows"]["commissions.csv"]), 18)
