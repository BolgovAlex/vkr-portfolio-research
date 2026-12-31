"""Искусственные тесты разложения, времени и парных выборок"""

import math
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import numpy as np


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134 import feed
from r134.results.sol_2 import metrics, run, stream
from r134.results.sol_2.api import (
    MONTHLY_THRESHOLD, Closed, Refusal, close, conclusion, decision, decompose, log_factor,
)


FEE = 0.0003
PAIR = ("B", "H")
DAY = "2020-11-30"
END = "2020-12-31"
FOLLOW = "2021-01-29"


def model(q, r, fee=0.0, nav=100_000.0):
    fee_log = math.log1p(-fee)
    net = fee_log + (math.log1p(q * r) if r is not None else 0)
    return Closed(nav, nav * math.exp(net), q, r, fee_log, net, False)


def statement(x, *, c=None, e=0.0, nav=100_000.0, prior="STRICT") -> dict:
    if c is None:
        c = (0.0,) * len(x)
    turnover = math.fsum((e, *(abs(a - b) for a, b in zip(x, c, strict=True))))
    return dict(nav=nav, x=x, c=c, e=e, fee=FEE * turnover, turnover=turnover, prior=prior)


def event_rows(grid, targets, actual):
    """Самостоятельно построить вымышленную ленту из явного умножения"""
    states = {b: (100_000.0, {}, "STRICT") for b in feed.BOOKS}
    tape = []
    preceding = ()
    for (day, end), x, responses in zip(grid, targets, actual, strict=True):
        keys = tuple(f"TEST_{i}" for i in range(len(responses)))
        links = {k: k for k in keys if k in preceding}
        saved, closing = {}, {}
        for book in feed.BOOKS:
            nav, positions, phase = states[book]
            c = tuple(positions.get(links.get(k), 0.0) for k in keys)
            e = sum(value for k, value in positions.items() if k not in links.values())
            weights = x[book] if isinstance(x, dict) else x
            order = statement(weights, c=c, e=e, nav=nav, prior=phase)
            changes = tuple(0.0 if r is None else r for r in responses)
            missed = math.fsum(w for w, r in zip(weights, responses) if r is None)
            multiplier = 1 - order["fee"] + math.fsum(w * r for w, r in zip(weights, changes))
            saved[book] = order
            closing[book] = dict(nav=nav * multiplier, multiplier=multiplier, missing_weight=missed)
            states[book] = (nav * multiplier,
                            {k: w * (1 + r) / multiplier for k, w, r in zip(keys, weights, changes)},
                            "FLAT" if missed > 0 else phase)
        tape.extend([
            ("signal", dict(job=dict(day=day, end=end, keys=keys, links=links, ready=bool(keys)), books=saved)),
            ("close", dict(day=day, end=end, actual=responses, books=closing)),
        ])
        preceding = keys
    return tape


class AttributionTests(unittest.TestCase):
    def test_exact_two_paths_mean_and_reversal(self):
        x = model(0.65, 0.12, 0.0005)
        y = model(0.55, -0.02, 0.0003)
        f = decompose(x, y)
        l00, l10, l01, l11 = (math.log1p(q * r) for q, r in
                               ((0.55, -0.02), (0.65, -0.02), (0.55, 0.12), (0.65, 0.12)))
        self.assertAlmostEqual(f.q_first, l10 - l00)
        self.assertAlmostEqual(f.r_second, l11 - l10)
        self.assertAlmostEqual(f.r_first, l01 - l00)
        self.assertAlmostEqual(f.q_second, l11 - l01)
        self.assertAlmostEqual(f.equity_share, (l10 - l00 + l11 - l01) / 2)
        self.assertAlmostEqual(f.selection, (l11 - l10 + l01 - l00) / 2)
        self.assertAlmostEqual(f.fee, math.log(0.9995 / 0.9997))
        self.assertAlmostEqual(f.total, f.fee + f.equity_share + f.selection, 14)
        reverse = decompose(y, x)
        self.assertAlmostEqual(reverse.q_first, -f.q_second)
        self.assertAlmostEqual(reverse.selection, -f.selection)

    def test_zero_and_two_zero_exposures(self):
        cash = model(0.0, None, 0.0002)
        risky = model(0.6, -0.3)
        one = decompose(risky, cash)
        self.assertEqual((one.r_first, one.r_second, one.selection), (0.0, 0.0, 0.0))
        self.assertAlmostEqual(one.q_first, math.log1p(-0.18))
        self.assertAlmostEqual(one.q_second, math.log1p(-0.18))
        two = decompose(cash, model(0.0, None))
        self.assertEqual((two.equity_share, two.selection), (0.0, 0.0))
        self.assertAlmostEqual(two.total, math.log1p(-0.0002))

    def test_fee_paid_for_cash_with_old_exits_once(self):
        f = decision(statement((), e=0.4), 0, FEE)
        result = close(f, (), dict(nav=99988, multiplier=0.99988, missing_weight=0), strict=True)
        self.assertAlmostEqual(result.log_net, math.log1p(-0.00012))
        self.assertEqual(result.q, 0.0)
        self.assertIsNone(result.r)

    def test_small_positive_missing_is_unknown_and_zero_is_irrelevant(self):
        tiny = 1e-18
        f = decision(statement((tiny, 0.0)), 2, FEE)
        row = dict(nav=100000, multiplier=1, missing_weight=tiny)
        with self.assertRaises(Refusal) as denied:
            close(f, (None, None), row, strict=True)
        self.assertEqual(denied.exception.status, "UNKNOWN")
        substitute = close(f, (None, None), row, strict=False)
        self.assertTrue(substitute.substituted)
        self.assertEqual(substitute.r, 0)
        with self.assertRaisesRegex(Refusal, "MISSING_WEIGHT_IDENTITY"):
            close(f, (None, None), row | {"missing_weight": 0.0}, strict=False)
        zero = close(decision(statement((0.0,)), 1, FEE), (None,), row | {"missing_weight": 0.0}, strict=True)
        self.assertFalse(zero.substituted)

    def test_reject_invalid_log_domain_and_inadmissible_carry(self):
        with self.assertRaises(Refusal):
            log_factor(0.8, -2.0)
        with self.assertRaisesRegex(Refusal, "STATE_CARRY"):
            decision(statement((0.07,), prior="STRICT"), 1, FEE, (100_000, "FLAT"))

    def test_order_priority_can_disagree(self):
        row = dict(period="STRICT", group="ALL", pair="B/H", status="STRICT",
                   equity_share_bps=-7, selection_bps=-6, q_first_bps=-11, q_second_bps=-3,
                   r_second_bps=-2, r_first_bps=-10)
        result = metrics.priority([row])
        self.assertEqual((result["average"], result["q_then_r"], result["r_then_q"]),
                         ("EQUITY_SHARE", "EQUITY_SHARE", "SELECTION"))
        self.assertFalse(result["stable"])


class StreamTests(unittest.TestCase):
    def test_signal_is_frozen_before_source_can_mutate_the_next_input(self):
        tape = event_rows([(DAY, END)], [(0.05,)], [(0.2,)])
        signal, valuation = tape

        def source():
            yield signal
            # Пакет закрытия не должен влиять на уже сохраненные до него веса
            signal[1]["books"]["B"]["x"] = (0.09,)
            yield valuation

        result, scope, issue = stream.collect(source(), [(DAY, END)], strict_end=END, fee_rate=FEE)
        self.assertIsNone(issue)
        self.assertEqual(scope["evaluated"], 1)
        self.assertAlmostEqual(result[0].books["B"].q, 0.05 / (1 - 0.05 * FEE))

    def test_invalid_signal_stops_without_reading_next_outcome(self):
        tape = event_rows([(DAY, END)], [(0.05,)], [(0.2,)])
        tape[0][1]["books"]["M"]["fee"] = 0.1

        def guarded():
            yield tape[0]
            raise AssertionError("Исход затребован до проверки")

        rows, _, issue = stream.collect(guarded(), [(DAY, END)], strict_end=END, fee_rate=FEE)
        self.assertEqual(rows, [])
        self.assertEqual((issue["book"], issue["stage"], issue["reason"]), ("M", "DECISION", "FEE_IDENTITY"))

    def test_cash_month_in_strict_scope_and_changed_calendar_stops(self):
        grid = [(DAY, END), (END, FOLLOW)]
        source = event_rows(grid, [(0.06,), ()], [(0.05,), ()])
        rows, counts, issue = stream.collect(source, grid, strict_end=FOLLOW, fee_rate=FEE)
        self.assertIsNone(issue)
        self.assertEqual(counts, {"signals": 2, "ready": 1, "strict_signals": 2, "strict_ready": 1, "evaluated": 2})
        self.assertLess(rows[-1].books["H"].log_fee, 0)
        changed = deepcopy(source)
        changed[-1][1]["end"] = "2021-01-28"
        saved, _, refusal = stream.collect(changed, grid, strict_end=FOLLOW, fee_rate=FEE)
        self.assertEqual(len(saved), 1)
        self.assertEqual(refusal["reason"], "OUTCOME_GRID")

    def test_missing_in_strict_and_flat_have_distinct_statuses(self):
        tape = event_rows([(DAY, END)], [(0.05,)], [(None,)])
        strict, _, why = stream.collect(tape, [(DAY, END)], strict_end=END, fee_rate=FEE)
        later, counts, issue = stream.collect(tape, [(DAY, END)], strict_end=DAY, fee_rate=FEE)
        self.assertEqual(strict, [])
        self.assertEqual(why["status"], "UNKNOWN")
        self.assertIsNone(issue)
        self.assertTrue(later[0].books["H"].substituted)
        self.assertEqual(counts["evaluated"], 0)


class MetricTests(unittest.TestCase):
    def test_capital_ratio_normalizes_different_tail_openings(self):
        grid = [(DAY, END), (END, FOLLOW), (FOLLOW, "2021-02-26")]
        weights = {"B": (0.03,), "H": (0.07,), "M": (0.05,), "E": (0.04,)}
        tape = event_rows(grid, [weights] * 3, [(0.2,), (-0.1,), (0.1,)])
        rows, _, issue = stream.collect(tape, grid, strict_end=END, fee_rate=FEE)
        self.assertIsNone(issue)
        late = metrics.rollup("LATE", "ALL", rows[1:], PAIR, True)
        self.assertNotEqual(late["left_open_usd"], late["right_open_usd"])
        self.assertAlmostEqual(late["capital_residual_bps"], 0, 11)
        expected = late["left_end_usd"]/late["left_open_usd"] / (late["right_end_usd"]/late["right_open_usd"])
        self.assertAlmostEqual(late["relative_factor"], expected)
        self.assertAlmostEqual(late["left_net_change_usd"], late["left_end_usd"] - late["left_open_usd"])

    def test_remove_full_year_from_sum_and_check_sign(self):
        cal = [(DAY, END), (END, FOLLOW), (FOLLOW, "2021-02-26"), ("2021-02-26", "2021-03-31")]
        weights = {"B": (0.08,), "H": (0.02,), "M": (0.04,), "E": (0.05,)}
        tape = event_rows(cal, [weights] * 4, [(0.5,), (-0.1,), (-0.1,), (-0.1,)])
        rows, _, why = stream.collect(tape, cal, strict_end=cal[-1][1], fee_rate=FEE)
        self.assertIsNone(why)
        # Первому году добавляем предшествующий денежный переход для открытых агрегатов
        old_day, old_end = "2020-09-30", DAY
        empty_tape = event_rows([(old_day, old_end)], [()], [()])
        old, _, _ = stream.collect(empty_tape, [(old_day, old_end)], strict_end=old_end, fee_rate=FEE)
        all_rows = old + rows
        with patch.dict(metrics.COUNTS, {"STRICT": 5}):
            years = list(metrics.leave_years("STRICT", all_rows, PAIR))
        self.assertTrue(years[0]["switches_sign"])
        self.assertAlmostEqual(years[0]["without_total_bps"], years[1]["year_total_bps"])

    def test_no_public_money_for_one_month_found_by_subtraction(self):
        source = event_rows([(DAY, END)], [(0.04,)], [(0.05,)])
        rows, _, _ = stream.collect(source, [(DAY, END)], strict_end=END, fee_rate=FEE)
        self.assertIsNone(metrics.rollup("STRICT", "ALL", rows, PAIR, False)["total_bps"])
        self.assertIsNone(metrics.rollup("STRICT", "CASH", [], PAIR, True, 1)["fee_bps"])

    def test_blocks_wrap_and_truncate_and_quantile_is_linear(self):
        class Fixed:
            def integers(self, low, high, size):
                assert (low, high, size) == (0, 5, (2, 2))
                return np.array([[4, 1], [1, 0]])

        indices = metrics.block_indices(5, 3, 2, Fixed())
        self.assertEqual(indices.tolist(), [[4, 0, 1, 1, 2], [1, 2, 3, 0, 1]])
        lo, hi = metrics.percentile([0, 0, 0, 0, 5], indices)
        self.assertAlmostEqual(lo, 0.025)
        self.assertAlmostEqual(hi, 0.975)
        fixed = metrics.block_indices(7, 3, 10, np.random.default_rng(metrics.SEED))
        again = metrics.block_indices(7, 3, 10, np.random.default_rng(metrics.SEED))
        np.testing.assert_array_equal(fixed, again)

    def test_incomplete_windows_cannot_report_inference(self):
        all_intervals = list(metrics.intervals({"STRICT": [], "FLAT": []}))
        self.assertEqual(len(all_intervals), 18)
        self.assertTrue(all(row["mean_bps"] is None and row["growth_rule"] == "UNKNOWN" for row in all_intervals))

    def test_section_renders_structural_absence_as_unknown(self):
        periods = {name: [] for name in metrics.COUNTS}
        effects = list(metrics.decompositions(periods))
        fields = dict(signals=0, ready=0, strict_signals=0, strict_ready=0, evaluated=0)
        data = dict(scope=fields, priority=metrics.priority(effects), effects=effects,
                    intervals=list(metrics.intervals(periods)), years_overview=metrics.year_overview([]))
        text = run.section(data)
        self.assertIn("Приоритет остается UNKNOWN", text)
        self.assertIn("Максимальная абсолютная невязка суммы трех вкладов", text)

    def test_growth_classification_thresholds(self):
        d = MONTHLY_THRESHOLD
        for mean, lo, hi, rule in (
            (d, d / 2, d * 2, "CANDIDATE"), (-d, -d * 2, -d / 2, "CONTROL"),
            (0, -d / 2, d / 2, "PRACTICALLY_EQUAL"),
            (d, 0, d * 2, "INCONCLUSIVE"), (0, -d, d / 2, "INCONCLUSIVE"),
        ):
            with self.subTest(rule=rule):
                self.assertEqual(conclusion(mean, lo, hi), rule)


if __name__ == "__main__":
    unittest.main()
