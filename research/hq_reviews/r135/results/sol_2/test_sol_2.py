"""Авторские проверки без частных данных и переоценки прогноза"""

import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r135 import feed
from r135.results.sol_2 import metrics, run, stream
from r135.results.sol_2.api import compare


D0 = "2021-10-29"
D1 = "2021-11-30"
D2 = "2021-12-31"
PAIR = ("logit", "low_vol")
ROOT = Path("unused")


def packet(left, right, returns, lost, fee=0.00006):
    return dict(weights={"l": tuple(left), "r": tuple(right)}, actual=returns, lost=lost, order=dict(fee=fee))


def eligible(day=D0, end=D1, next_ready=True):
    x = (0.06, 0.05, 0.04)
    c = (0.04, 0.04, 0.04)
    t = 0.04
    order = dict(x=x, c=c, e=0.01, turnover=t, fee=t * feed.FEE, nav=100_000.0, prior="STRICT")
    moves = dict(logit=(0, 1, 0.01), low_vol=(1, 0, 0.005), tenure=None)
    weights = {name: feed.allocation(order, move) for name, move in moves.items()} | {"keep": x}
    lost = (0, 1, 0) if next_ready else (1, 1, 1) if next_ready is False else None
    return dict(day=day, end=end, ready=True, rank_ok=True, link_ok=True, order=order,
                moves=moves, weights=weights, actual=(0.20, -0.10, 0.05), lost=lost, next_ready=next_ready)


def month(i, values, next_ready=True):
    day = f"2020-{i:02}-01"
    end = f"2020-{i:02}-28"
    event = stream.Effect(dict.fromkeys(stream.METRICS, values), 0.001, 0, True, 0, 0)
    return stream.Month(day, end, True, True, True, next_ready, 100000 * i, "STRICT", {PAIR: event})


class ApiTests(unittest.TestCase):
    def test_exact_five_signed_contrasts_and_json(self):
        r = packet((0.06, 0.03), (0.03, 0.06), (0.1, -0.2), (1, 0), 0.001)
        result = compare(r, "l", "r")
        self.assertEqual(set(result), set(stream.METRICS))
        self.assertAlmostEqual(result["lost_mass"], 0.03)
        self.assertAlmostEqual(result["lost_value"], 0.033)
        self.assertAlmostEqual(result["simple"], 0.009)
        self.assertAlmostEqual(result["growth"], math.log((0.999 + 0.006 - 0.006) / (0.999 + 0.003 - 0.012)))
        self.assertAlmostEqual(result["sale_fee"], feed.FEE * 0.033)
        reverse = compare(r, "r", "l")
        self.assertTrue(all(isinstance(v, float) for v in result.values()))
        for key in result:
            self.assertAlmostEqual(reverse[key], -result[key], 14)
        json.dumps(result, allow_nan=False)

    def test_identical_weights_keep_unknown_growth_without_blocking_differences(self):
        r = packet((0.05, 0), (0.05, 0), (None, None), (1, 1))
        self.assertEqual(compare(r, "l", "r"), dict(lost_mass=0., lost_value=0., sale_fee=0., growth=None, simple=0.))

    def test_cancel_common_positive_position_first(self):
        r = packet((0.04, 0.025, 0.05), (0.04, 0.02, 0.055), (None, 0.2, 0.05), (1, 1, 0))
        v = compare(r, "l", "r")
        self.assertAlmostEqual(v["lost_mass"], 0.005)
        self.assertAlmostEqual(v["lost_value"], 0.006)
        self.assertAlmostEqual(v["simple"], 0.00075)
        self.assertIsNone(v["growth"])

    def test_unknown_changed_but_carried_position_does_not_spoil_exit_value(self):
        r = packet((0.05, 0.01), (0.01, 0.05), (0.2, None), (1, 0))
        v = compare(r, "l", "r")
        self.assertAlmostEqual(v["lost_value"], 0.048)
        self.assertIsNone(v["simple"])
        self.assertIsNone(v["growth"])

    def test_unknown_changed_exit_spoils_value_and_not_mass(self):
        r = packet((0.05, 0.01), (0.01, 0.05), (0.2, None), (1, 1))
        v = compare(r, "l", "r")
        self.assertAlmostEqual(v["lost_mass"], 0.0)
        self.assertIsNone(v["lost_value"])
        self.assertIsNone(v["sale_fee"])

    def test_censor_only_transfer(self):
        r = packet((0.03, 0.07), (0.04, 0.06), (-0.3, 0.1), None)
        v = compare(r, "l", "r")
        for key in stream.TRANSFER:
            self.assertIsNone(v[key])
        self.assertAlmostEqual(v["simple"], 0.004)
        self.assertGreater(v["growth"], 0)

    def test_keep_small_nonzero_move_and_coefficient(self):
        r = packet((1e-18,), (0.0,), (0.25,), (1,))
        v = compare(r, "l", "r")
        self.assertEqual(v["lost_mass"], 1e-18)
        self.assertEqual(v["simple"], 2.5e-19)
        self.assertGreater(v["growth"], 0)
        r["actual"] = (None,)
        v = compare(r, "l", "r")
        self.assertIsNone(v["lost_value"])
        self.assertIsNone(v["simple"])

    def test_equal_commission_checked_once_in_dollar_amounts(self):
        r = eligible()
        v = compare(r, *PAIR)
        log_error, usd_error = stream.dollar_check(r, *PAIR, v)
        self.assertLess(log_error, 1e-12)
        self.assertLess(usd_error, 1e-8)
        self.assertAlmostEqual(v["simple"] * r["order"]["nav"], -450.0)
        # Отдельная модельная комиссия будущей продажи не входит в текущий рост
        self.assertNotEqual(v["sale_fee"], 0.0)

    def test_invalid_inputs_not_treated_as_missing(self):
        good = packet((0.04,), (0.05,), (0.1,), (1,))
        bad = (good | {"actual": ()}, good | {"actual": (-1.1,)}, good | {"lost": (2,)},
               good | {"order": {"fee": float("nan")}})
        for row in bad:
            with self.subTest(row=row), self.assertRaises(ValueError):
                compare(row, "l", "r")


class StreamTests(unittest.TestCase):
    def test_common_refusal_cannot_be_converted_to_unchanged_book(self):
        r = eligible(next_ready=False)
        out = stream.measure(r, D0, D1, False)
        stats = out.effects[PAIR].values
        self.assertAlmostEqual(stats["lost_mass"], 0)
        self.assertAlmostEqual(stats["lost_value"], stats["simple"])
        r["lost"] = (1, 0, 1)
        with self.assertRaisesRegex(ValueError, "COMMON_REFUSAL_MASK"):
            stream.measure(r, D0, D1, False)

    def test_only_empty_callback_to_common_feed_and_no_mutation(self):
        sample = eligible(D1, D2, None)
        original = dict(sample["weights"])
        with patch.object(feed, "DAYS", (D1,)), patch.object(feed, "walk", return_value=iter([sample])) as walk:
            rows, scope, stop = stream.read(ROOT)
        self.assertIsNone(stop)
        self.assertEqual(scope["signals"], 1)
        self.assertEqual(walk.call_args.args[1]({"day": D1, "weights": None}), {})
        self.assertEqual(sample["weights"], original)
        self.assertEqual(rows[0].effects[PAIR].values["lost_value"], None)

    def test_bad_date_stops_at_boundary_and_preserves_prefix(self):
        r = eligible(D1, D2, None)
        r["end"] = "2021-12-30"
        rows, _, stop = stream.collect([eligible(), r], [(D0, D1), (D1, D2)], D1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(stop, {"status": "STOP", "day": D1, "reason": "CALENDAR"})

    def test_no_move_present_and_unknown_common_value_are_separate(self):
        r = eligible(D1, D2, None)
        for key in ("logit", "low_vol", "tenure"):
            r["moves"][key] = None
            r["weights"][key] = r["weights"]["keep"]
        r["actual"] = (None, 0.1, 0.0)
        sample = stream.measure(r, D1, D2, True)
        result = sample.effects[PAIR]
        self.assertEqual((result.left_move, result.right_move, result.distinct), (0.0, 0.0, False))
        self.assertIsNone(result.values["growth"])
        self.assertEqual(result.values["simple"], 0.0)


class MetricTests(unittest.TestCase):
    def test_censored_calendar_and_tiny_group_privacy(self):
        samples = [month(1, -0.01, False), month(2, 0.02), month(3, 0.0, None)]
        periods = dict(STRICT=samples[:2], LATE=samples[2:], FULL=samples)
        self.assertEqual(len(metrics.calendar(samples, "growth")), 3)
        self.assertEqual(len(metrics.calendar(samples, "lost_value")), 2)
        with patch.dict(metrics.COUNTS, dict(STRICT=2, LATE=1, FULL=3)):
            published = [r for r in metrics.by_next(periods)
                         if r["pair"] == "logit/low_vol" and r["metric"] == "lost_value"]
        refusal = next(r for r in published if (r["period"], r["group"]) == ("STRICT", "COMMON_REFUSAL"))
        rest = next(r for r in published if (r["period"], r["group"]) == ("STRICT", "OTHER"))
        self.assertEqual((refusal["pairs"], refusal["effect_sign"], refusal["sum_usd"]), (1, "NEGATIVE", None))
        self.assertEqual((rest["pairs"], rest["effect_sign"], rest["sum_usd"]), (1, "POSITIVE", None))

    def test_mask_triangle_checks_overlapping_horizons(self):
        def sample(i, lv, vlk, lk):
            names = (("logit", "low_vol"), ("low_vol", "keep"), ("logit", "keep"))
            effects = {pair: stream.Effect(dict.fromkeys(stream.METRICS, value), 0.001, 0, True, 0, 0)
                       for pair, value in zip(names, (lv, vlk, lk), strict=True)}
            return stream.Month(D0, D1, True, True, True, True, 100000 * i, "STRICT", effects)

        strict = [sample(i, 0.01, 0.01, 0.02) for i in range(1, 4)]
        late = [sample(5, None, None, 0.01), sample(6, None, None, 0.0)]
        periods = dict(STRICT=strict, LATE=late, FULL=strict + late)
        self.assertEqual(metrics.restricted_control(periods)["lost_value"], {"LATE", "FULL"})
        with patch.dict(metrics.COUNTS, {"STRICT": 3, "LATE": 2, "FULL": 5}):
            views = {(row["period"], row["pair"]): row for row in metrics.summaries(periods)
                     if row["metric"] == "growth"}
        self.assertEqual(views["FULL", "low_vol/keep"]["reason"], "MASK_TRIANGLE")
        self.assertIsNone(views["FULL", "low_vol/keep"]["mean_bps"])
        self.assertIsNotNone(views["STRICT", "low_vol/keep"]["mean_bps"])
        self.assertIsNotNone(views["FULL", "logit/low_vol"]["mean_bps"])

    def test_masked_denominator_and_empty_replicate(self):
        values = (None, 2.0, 6.0, None)
        indexes = np.array([[0, 1], [1, 2], [0, 3], [2, 3]])
        lo, hi, used = metrics.masked_interval(values, indexes)
        self.assertEqual(used, 3)
        self.assertAlmostEqual(lo, 2.1)
        self.assertAlmostEqual(hi, 5.9)

    def test_circular_blocks_are_truncated_to_calendar(self):
        class Fixed:
            def integers(self, start, end, size):
                assert (start, end, size) == (0, 5, (1, 2))
                return np.array([[4, 1]])

        self.assertEqual(metrics.block_indices(5, 3, 1, Fixed()).tolist(), [[4, 0, 1, 1, 2]])

    def test_signed_growth_rule_applies_even_with_transfer_gain(self):
        stats = [dict(period="STRICT", pair="logit/low_vol", metric="lost_mass", mean_bps=-1),
                 dict(period="STRICT", pair="logit/low_vol", metric="growth", mean_bps=1),
                 dict(period="STRICT", pair="logit/keep", metric="growth", mean_bps=-0.1)]
        interval = [dict(period="STRICT", pair="logit/low_vol", metric="lost_value", block_months=6, upper_bps=-0.1)]
        v = metrics.decision(stats, interval)
        self.assertEqual((v["mechanism"], v["economics"]), ("SUPPORTED", "REJECT"))
        stats[-1]["mean_bps"] = 0
        self.assertEqual(metrics.decision(stats, interval)["economics"], "CANDIDATE")
        interval[0]["upper_bps"] = 0
        self.assertEqual(metrics.decision(stats, interval)["mechanism"], "NOT_CONFIRMED")

    def test_blank_report_keeps_unknown_and_serializes(self):
        periods = dict.fromkeys(metrics.COUNTS, [])
        stats, ci = list(metrics.summaries(periods)), list(metrics.intervals(periods))
        scope = dict.fromkeys(("signals", "ready", "strict_signals", "strict_ready", "strict_rank_ok", "strict_link_ok"), 0)
        report = dict(contrasts=stats, intervals=ci, scope=scope, audit={"max_usd_error": None},
                      next_state=list(metrics.by_next(periods)), moves=list(metrics.movement(periods)),
                      decision=metrics.decision(stats, ci))
        self.assertIn("остается UNKNOWN", run.section(report))
        self.assertEqual(len(ci), 81)
        json.dumps(report, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
