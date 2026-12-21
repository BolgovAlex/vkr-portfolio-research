import csv
import sys
import unittest
from fractions import Fraction
from itertools import combinations_with_replacement, product
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bounds import control_step, extrema, replay_prices, step_prices
from market import Pool, _HEADERS, load_tables


MODELS = ("H", "B", "M")
SIDES = ("BUY", "SELL")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
MODES = ("FULL_CAP", "FREE_CAP")
SAME_NAV = dict.fromkeys(MODELS, Fraction(10_000))
DIFFERENT_NAV = {"H": Fraction(9023), "B": Fraction(14_991), "M": Fraction(7301)}


def synthetic_pool(side, quantities, close=Fraction(100), gap=Fraction(1)):
    limit = close + gap if side == "BUY" else close - gap
    qty = dict(zip(MODELS, quantities, strict=True))
    return Pool("2020-01-02", "SYNTHETIC", side, close, limit, qty)


def prices_from_deviations(pool, deviations):
    if pool.side == "BUY":
        return tuple(pool.close + deviation for deviation in deviations)
    return tuple(pool.close - deviation for deviation in deviations)


def direct_fill(qty, side, close, prices):
    prefix = prices[:qty]
    filled = len(prefix)
    gross = sum(prefix, Fraction(0))
    walk = gross - close * filled if side == "BUY" else close * filled - gross
    fee = gross * Fraction(3, 10_000)
    return qty, filled, walk, gross, fee


def direct_bps(pool, nav, pair, prices):
    costs = []
    for model in pair:
        _, _, walk, _, fee = direct_fill(pool.qty[model], pool.side, pool.close, prices)
        costs.append((walk + fee) / nav[model])
    return 10_000 * (costs[1] - costs[0])


def enumerated_edges(pool, nav, pair, departure, mode):
    capacity = max(pool.qty.values())
    capacities = (capacity,) if mode == "FULL_CAP" else range(capacity + 1)
    levels = (0, departure / 2, departure) if departure else (0,)
    scores = []
    step_scores = []
    for available in capacities:
        for deviations in combinations_with_replacement(levels, available):
            scores.append(direct_bps(pool, nav, pair, prices_from_deviations(pool, deviations)))

        # Ступени перебираются и между узлами количеств
        for at_close in range(available + 1):
            deviations = (0,) * at_close + (departure,) * (available - at_close)
            score = direct_bps(pool, nav, pair, prices_from_deviations(pool, deviations))
            step_scores.append((score, available, at_close))

    edges = []
    for value in (min(scores), max(scores)):
        candidates = (
            (available, -at_close)
            for score, available, at_close in step_scores
            if score == value
        )
        available, negative_at_close = min(candidates)
        edges.append((value, available, -negative_at_close))
    return edges


def fill_fields(fill):
    return fill.qty, fill.filled, fill.walk_usd, fill.gross_usd, fill.fee_usd


class BoundsTests(unittest.TestCase):
    def check_against_enumeration(self, pool, nav, pair, radius, departure, mode):
        with self.subTest(side=pool.side, qty=pool.qty, close=pool.close, limit=pool.limit,
                          nav=nav, pair=pair, radius=radius, mode=mode):
            expected = enumerated_edges(pool, nav, pair, departure, mode)
            actual = extrema(pool, nav, pair, radius, mode)
            for edge, (value, capacity, at_close) in zip(actual, expected, strict=True):
                self.assertEqual((edge.value, edge.step.capacity, edge.step.at_close),
                                 (value, capacity, at_close))
                deviations = (0,) * at_close + (departure,) * (capacity - at_close)
                expected_prices = prices_from_deviations(pool, deviations)
                prices = step_prices(pool, edge.step)
                self.assertEqual(prices, expected_prices)
                self.assertEqual(direct_bps(pool, nav, pair, prices), value)
                fills = replay_prices(pool, radius, prices)
                self.assertEqual(set(fills), set(MODELS))
                for model in MODELS:
                    self.assertEqual(fill_fields(fills[model]),
                                     direct_fill(pool.qty[model], pool.side, pool.close, prices))

    def test_all_tiny_quantities(self):
        quantities_grid = product(range(4), repeat=3)
        for side, quantities in product(SIDES, quantities_grid):
            pool = synthetic_pool(side, quantities)
            for nav, pair, mode in product((SAME_NAV, DIFFERENT_NAV), PAIRS, MODES):
                self.check_against_enumeration(pool, nav, pair, "LIMIT", Fraction(1), mode)

    def test_exact_radii_and_limit_clipping(self):
        scenarios = (
            ("100", "0.30", ("0", "0.01", "0.10", "0.30", "0.30")),
            ("80", "1.17", ("0", "0.008", "0.08", "0.80", "1.17")),
        )
        for close, gap, departures in scenarios:
            radii = tuple(zip(("0", "1", "10", "100", "LIMIT"), departures))
            for side, pair, mode, (radius, departure) in product(SIDES, PAIRS, MODES, radii):
                pool = synthetic_pool(side, (1, 3, 2), Fraction(close), Fraction(gap))
                self.check_against_enumeration(
                    pool, DIFFERENT_NAV, pair, radius, Fraction(departure), mode
                )

    def test_hq_buy_and_sell_prefix_amounts(self):
        examples = (
            ("BUY", "100.10", "200.10", "0.06003"),
            ("SELL", "99.90", "199.90", "0.05997"),
        )
        for side, last, gross, fee in examples:
            with self.subTest(side=side):
                pool = synthetic_pool(side, (3, 1, 0))
                prices = (Fraction(100), Fraction(last))
                fills = replay_prices(pool, "10", prices)
                self.assertEqual(fill_fields(fills["H"]),
                                 (3, 2, Fraction("0.10"), Fraction(gross), Fraction(fee)))
                self.assertEqual(fill_fields(fills["B"]), (1, 1, 0, 100, Fraction("0.03")))
                self.assertEqual(fill_fields(fills["M"]), (0, 0, 0, 0, 0))

    def test_hq_control_capacity_and_close_prefix(self):
        for side, mode, capacity, at_close in (
            ("BUY", "FULL_CAP", 5, 2), ("BUY", "FREE_CAP", 2, 1),
            ("SELL", "FULL_CAP", 5, 2), ("SELL", "FREE_CAP", 2, 1),
        ):
            with self.subTest(side=side, mode=mode):
                pool = synthetic_pool(side, (5, 3, 1))
                step = control_step(pool, "10", mode)
                self.assertEqual((step.capacity, step.at_close), (capacity, at_close))
                last = Fraction("100.10" if side == "BUY" else "99.90")
                prices = step_prices(pool, step)
                expected_prices = (Fraction(100),) * at_close + (last,) * (capacity - at_close)
                self.assertEqual(prices, expected_prices)
                fills = replay_prices(pool, "10", prices)
                for model in MODELS:
                    self.assertEqual(fill_fields(fills[model]),
                                     direct_fill(pool.qty[model], pool.side, pool.close, prices))

    def test_zero_available_volume(self):
        pool = synthetic_pool("BUY", (1, 0, 0))
        step = control_step(pool, "10", "FREE_CAP")
        self.assertEqual((step.capacity, step.at_close, step_prices(pool, step)), (0, 0, ()))
        fills = replay_prices(pool, "10", ())
        self.assertEqual(fill_fields(fills["H"]), (1, 0, 0, 0, 0))
        self.assertEqual(fill_fields(fills["B"]), (0, 0, 0, 0, 0))
        self.assertEqual(fill_fields(fills["M"]), (0, 0, 0, 0, 0))

    def test_equal_limit_and_close_keep_volume_commission(self):
        pool = synthetic_pool("SELL", (1, 3, 0), gap=Fraction(0))
        low, high = extrema(pool, SAME_NAV, ("B", "H"), "LIMIT", "FULL_CAP")
        self.assertEqual((low.value, high.value), (Fraction("-0.06"), Fraction("-0.06")))
        self.assertEqual((low.step.capacity, low.step.at_close), (3, 3))
        self.assertEqual((high.step.capacity, high.step.at_close), (3, 3))
        low, high = extrema(pool, SAME_NAV, ("B", "H"), "LIMIT", "FREE_CAP")
        self.assertEqual((low.value, high.value), (Fraction("-0.06"), 0))
        self.assertEqual((low.step.capacity, low.step.at_close), (3, 3))
        self.assertEqual((high.step.capacity, high.step.at_close), (0, 0))

    def test_equal_quantities_with_different_nav(self):
        pool = synthetic_pool("BUY", (2, 2, 0))
        nav = {**SAME_NAV, "B": Fraction(20_000)}
        low, high = extrema(pool, nav, ("B", "H"), "LIMIT", "FULL_CAP")
        self.assertEqual((low.value, high.value), (Fraction("0.03"), Fraction("1.0303")))

    def test_both_pair_quantities_zero(self):
        for mode, pair in product(MODES, PAIRS):
            with self.subTest(mode=mode, pair=pair):
                quantities = tuple(0 if model in pair else 3 for model in MODELS)
                pool = synthetic_pool("BUY", quantities)
                self.check_against_enumeration(
                    pool, DIFFERENT_NAV, pair, "LIMIT", Fraction(1), mode
                )

    def test_rejects_prices_that_do_not_form_a_common_adverse_row(self):
        invalid_rows = (
            ("BUY", ("100.10", "100")),
            ("SELL", ("99.90", "100")),
            ("BUY", ("100.1001",)),
            ("SELL", ("99.8999",)),
            ("BUY", ("99.9999",)),
            ("SELL", ("100.0001",)),
            ("BUY", ("100", "100", "100", "100")),
        )
        for side, prices in invalid_rows:
            with self.subTest(side=side, prices=prices):
                pool = synthetic_pool(side, (3, 1, 0))
                with self.assertRaises(ValueError):
                    replay_prices(pool, "10", tuple(map(Fraction, prices)))

    def test_separate_price_rows_can_give_impossible_edge(self):
        pool = synthetic_pool("BUY", (1, 2, 0))
        low, high = extrema(pool, SAME_NAV, ("B", "H"), "LIMIT", "FULL_CAP")
        self.assertEqual((low.value, high.value), (Fraction("-1.0303"), Fraction("-0.03")))
        _, _, walk_b, _, fee_b = direct_fill(2, "BUY", Fraction(100), (Fraction(100),) * 2)
        _, _, walk_h, _, fee_h = direct_fill(1, "BUY", Fraction(100), (Fraction(101),))
        independent_bps = (walk_h + fee_h) - (walk_b + fee_b)
        self.assertEqual(independent_bps, Fraction("0.9703"))
        self.assertGreater(independent_bps, high.value)


class InputTests(unittest.TestCase):
    def test_bad_signal_is_assigned_to_its_execution_date(self):
        with TemporaryDirectory() as directory:
            source = Path(directory)
            for name, header in _HEADERS.items():
                with (source / name).open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=header)
                    writer.writeheader()
                    if name == "orders.csv":
                        writer.writerow({"signal": "2019-12-30", "execution": "2020-01-02"})
                        writer.writerow({"signal": "2020-01-31", "execution": "2020-02-03"})
            tables = load_tables(source)
        self.assertEqual(set(tables.errors), {"2019-12-31"})
        self.assertEqual(tables.errors["2019-12-31"].key, "orders.csv:2")
        self.assertEqual(len(tables.rows["orders.csv"]["2020-01-31"]), 1)


if __name__ == "__main__":
    unittest.main()
