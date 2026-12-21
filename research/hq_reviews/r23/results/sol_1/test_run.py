"""Искусственные проверки лимитного исполнения R23"""

from dataclasses import asdict, replace
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from market import ContractError, Order, Snapshot, read_snapshots
from sweep import execute


SYMBOL = "AMZN"
SIGNAL_NS = 36_000 * 10**9
ASKS = ((1_000_100, 100), (1_000_300, 150))
BIDS = ((999_900, 100), (999_700, 150))
SIDES = (("BUY", ASKS, 1), ("SELL", BIDS, -1))
NUMERIC_FIELDS = ("visible_shares", "unfilled_visible", "gross_usd", "fee_usd", "vwap_usd")


def snapshot(delay_ms=0, asks=ASKS, bids=BIDS):
    bound = SIGNAL_NS + delay_ms * 10**6
    return Snapshot(
        symbol=SYMBOL, bound_ns=bound, row=1 if delay_ms == 0 else 2,
        time_ps=bound * 1000 - 20_000_000, age_ps=20_000_000,
        asks=asks, bids=bids, status="OK", reason="",
    )


def order(side, shares, limit, delay_ms=0):
    order_id = f"{SYMBOL}-36000-{side}-{shares}-0"
    return Order(
        case_id=f"{order_id}-{delay_ms}", order_id=order_id, symbol=SYMBOL,
        signal_ns=SIGNAL_NS, arrival_ns=SIGNAL_NS + delay_ms * 10**6,
        delay_ms=delay_ms, side=side, shares=shares, offset_bp=0, limit_1e4=limit,
    )


class SweepTests(unittest.TestCase):
    def test_staff_control_and_mirror_use_exact_money(self):
        state = snapshot()
        controls = (
            ("BUY", ASKS, 1, "20004", "6.0012", "100.02"),
            ("SELL", BIDS, -1, "19996", "5.9988", "99.98"),
        )
        for side, quotes, direction, gross, fee, vwap in controls:
            with self.subTest(side=side):
                requested = order(side, 200, quotes[-1][0])
                fill, levels = execute(requested, state, state)
                self.assertEqual(fill, {
                    "case_id": requested.case_id, "status": "FULL", "visible_shares": 200,
                    "unfilled_visible": 0, "gross_usd": Fraction(gross), "fee_usd": Fraction(fee),
                    "vwap_usd": Fraction(vwap), "reason": "",
                })
                self.assertEqual(
                    [(step.level, step.price_1e4, step.available_shares,
                      step.taken_shares, step.remaining_shares) for step in levels],
                    [(1, quotes[0][0], 100, 100, 100), (2, quotes[1][0], 150, 100, 0)],
                )
                midpoint = Fraction(100)
                best = Fraction(quotes[0][0], 10**4)
                self.assertEqual(direction * (fill["vwap_usd"] - midpoint) * 10**4 / midpoint, 2)
                self.assertEqual(direction * (best - midpoint) * 10**4 / midpoint, 1)
                self.assertEqual(direction * (fill["vwap_usd"] - best) * 10**4 / midpoint, 1)

    def test_first_and_last_levels_include_limit_equality(self):
        state = snapshot()
        for side, quotes, _ in SIDES:
            for shares, index, status, visible in (
                (100, 0, "FULL", 100), (200, 0, "PARTIAL", 100), (250, 1, "FULL", 250),
            ):
                with self.subTest(side=side, shares=shares, index=index):
                    fill, levels = execute(order(side, shares, quotes[index][0]), state, state)
                    self.assertEqual(fill["status"], status)
                    self.assertEqual(fill["reason"], "")
                    self.assertEqual(fill["visible_shares"], visible)
                    self.assertEqual(fill["unfilled_visible"], shares - visible)
                    consumed = [step for step in levels if step.taken_shares]
                    self.assertEqual(len(consumed), index + 1)
                    self.assertEqual(consumed[-1].price_1e4, quotes[index][0])
                    self.assertEqual(consumed[-1].remaining_shares, shares - visible)

    def test_inside_limit_depth_is_a_bound_but_boundary_is_exact(self):
        state = snapshot()
        for side, quotes, direction in SIDES:
            with self.subTest(side=side):
                limit = quotes[-1][0]
                partial, _ = execute(order(side, 300, limit), state, state)
                unknown, levels = execute(order(side, 300, limit + direction * 100), state, state)
                self.assertEqual((partial["status"], partial["reason"]), ("PARTIAL", ""))
                self.assertEqual((unknown["status"], unknown["reason"]), ("UNKNOWN", "DEPTH"))
                self.assertEqual((unknown["visible_shares"], unknown["unfilled_visible"]), (250, 50))
                gross = Fraction(quotes[0][0] * 100 + quotes[1][0] * 150, 10**4)
                self.assertEqual(unknown["gross_usd"], gross)
                self.assertEqual(unknown["fee_usd"], gross * Fraction(3, 10**4))
                self.assertEqual(unknown["vwap_usd"], gross / 250)
                for field in NUMERIC_FIELDS:
                    self.assertEqual(unknown[field], partial[field], field)
                self.assertEqual([step.remaining_shares for step in levels], [200, 50])

    def test_limit_rejects_both_sides_with_empty_vwap(self):
        state = snapshot()
        for side, _, _ in SIDES:
            with self.subTest(side=side):
                requested = order(side, 100, 1_000_000)
                fill, levels = execute(requested, state, state)
                self.assertEqual(fill, {
                    "case_id": requested.case_id, "status": "REJECT", "visible_shares": 0,
                    "unfilled_visible": 100, "gross_usd": 0, "fee_usd": 0,
                    "vwap_usd": None, "reason": "",
                })
                self.assertFalse(any(step.taken_shares for step in levels))

    def test_comparison_uses_all_four_price_decimals(self):
        state = snapshot(asks=(ASKS[0], (1_000_301, 150)), bids=(BIDS[0], (999_699, 150)))
        for side, quotes, _ in SIDES:
            with self.subTest(side=side):
                fill, _ = execute(order(side, 200, quotes[-1][0]), state, state)
                self.assertEqual(fill["status"], "PARTIAL")
                self.assertEqual(fill["visible_shares"], 100)
                self.assertEqual(fill["vwap_usd"], Fraction(quotes[0][0], 10**4))

    def test_delay_can_reject_the_unchanged_signal_limit(self):
        state = snapshot()
        later = snapshot(100, asks=((1_000_200, 100), (1_000_400, 150)),
                         bids=((999_800, 100), (999_600, 150)))
        for side, quotes, _ in SIDES:
            with self.subTest(side=side):
                immediate = order(side, 100, quotes[0][0])
                delayed = order(side, 100, quotes[0][0], 100)
                initial, _ = execute(immediate, state, state)
                after, _ = execute(delayed, state, later)
                self.assertEqual(initial["status"], "FULL")
                self.assertEqual((after["status"], after["visible_shares"], after["reason"]), ("REJECT", 0, ""))
                self.assertEqual(delayed.limit_1e4, immediate.limit_1e4)

    def test_unavailable_snapshots_leave_all_numeric_fields_empty(self):
        known_signal, known_arrival = snapshot(), snapshot(100)
        unknown_signal = Snapshot(symbol=SYMBOL, bound_ns=SIGNAL_NS, row=None, time_ps=None, age_ps=None,
                                  asks=(), bids=(), status="UNKNOWN", reason="NO_PREVIOUS")
        unknown_arrival = replace(known_arrival, asks=(), bids=(), status="UNKNOWN", reason="HALTED")
        requested = order("BUY", 100, ASKS[0][0], 100)
        for signal, arrival, reason in (
            (None, known_arrival, "SIGNAL"), (unknown_signal, known_arrival, "SIGNAL"), (None, None, "SIGNAL"),
            (known_signal, None, "ARRIVAL"), (known_signal, unknown_arrival, "ARRIVAL"),
        ):
            with self.subTest(signal=signal, arrival=arrival):
                fill, levels = execute(requested, signal, arrival)
                self.assertEqual((fill["status"], fill["reason"]), ("UNKNOWN", reason))
                self.assertEqual(tuple(fill[field] for field in NUMERIC_FIELDS), (None,) * 5)
                self.assertFalse(levels)

    def test_vwap_is_monotone_for_all_positive_visible_pairs(self):
        state = snapshot()
        for side, quotes, direction in SIDES:
            with self.subTest(side=side):
                limit = quotes[-1][0] + direction * 100
                prices = []
                for shares in (50, 100, 101, 200, 250, 300):
                    fill, _ = execute(order(side, shares, limit), state, state)
                    self.assertGreater(fill["visible_shares"], 0)
                    prices.append(fill["vwap_usd"])
                for smaller, larger in combinations(prices, 2):
                    self.assertGreaterEqual(direction * (larger - smaller), 0)
                self.assertGreater(direction * (prices[-1] - prices[0]), 0)

    def test_alternative_cases_do_not_consume_shared_depth(self):
        state = snapshot()
        for side, quotes, _ in SIDES:
            with self.subTest(side=side):
                small = order(side, 100, quotes[-1][0])
                first = execute(small, state, state)
                large, _ = execute(order(side, 250, quotes[-1][0]), state, state)
                self.assertEqual((large["status"], large["visible_shares"]), ("FULL", 250))
                self.assertEqual(first, execute(small, state, state))


class SnapshotContractTests(unittest.TestCase):
    def read(self, *snapshots):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "snapshots.jsonl"
            path.write_text("".join(json.dumps(asdict(item)) + "\n" for item in snapshots), encoding="utf-8")
            return read_snapshots(path, SYMBOL)

    def expect_stop(self, *snapshots):
        with self.assertRaises(ContractError) as stopped:
            self.read(*snapshots)
        self.assertIn(SYMBOL, str(stopped.exception.key))
        self.assertIn(str(snapshots[-1].bound_ns), str(stopped.exception.key))
        return stopped.exception

    def test_inverted_asks_and_bids_stop_at_snapshot_key(self):
        source = snapshot()
        self.assertEqual(self.read(source)[SIGNAL_NS], source)
        for side in ("asks", "bids"):
            with self.subTest(side=side):
                invalid = replace(source, **{side: tuple(reversed(getattr(source, side)))})
                self.assertIn("порядок уровней", self.expect_stop(invalid).reason)

    def test_new_row_cannot_predate_a_previous_bound(self):
        first, later = snapshot(), snapshot(100)
        too_early = SIGNAL_NS * 1000 - 1
        inconsistent = replace(later, time_ps=too_early, age_ps=later.bound_ns * 1000 - too_early)
        self.assertIn("доступна на предыдущей границе", self.expect_stop(first, inconsistent).reason)

    def test_update_exactly_at_previous_bound_is_admissible_later(self):
        first, later = snapshot(), snapshot(100)
        time_at_signal = SIGNAL_NS * 1000
        later = replace(later, time_ps=time_at_signal, age_ps=later.bound_ns * 1000 - time_at_signal)
        self.assertEqual(self.read(first, later), {first.bound_ns: first, later.bound_ns: later})

    def test_same_row_cannot_halt_without_a_new_event(self):
        first, later = snapshot(), snapshot(100)
        halted = replace(
            later, row=first.row, time_ps=first.time_ps, age_ps=later.bound_ns * 1000 - first.time_ps,
            asks=(), bids=(), status="UNKNOWN", reason="HALTED",
        )
        self.assertIn("смена статуса без новой строки", self.expect_stop(first, halted).reason)

    def test_same_row_can_age_into_stale_without_a_new_event(self):
        first, later = snapshot(), snapshot(100)
        max_age = 60 * 10**12
        first = replace(first, time_ps=first.bound_ns * 1000 - max_age, age_ps=max_age)
        stale = replace(
            later, row=first.row, time_ps=first.time_ps, age_ps=later.bound_ns * 1000 - first.time_ps,
            asks=(), bids=(), status="UNKNOWN", reason="STALE",
        )
        self.assertEqual(self.read(first, stale), {first.bound_ns: first, stale.bound_ns: stale})


if __name__ == "__main__":
    unittest.main()
