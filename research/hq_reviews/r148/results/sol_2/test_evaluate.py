import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import evaluate
from release import Release
from run import _measure_mode, _partition, _sensitivity, write


def plan(values, cost):
    q = tuple(map(Q, values))
    cost = Q(cost)
    stock = sum(q)
    return dict(q=q, stock=stock, cost=cost, cash=1 - cost - stock)


def row(rates=(0.2, -0.25)):
    ray = plan(("0.06", "0.03"), "0.00013")
    best = plan(("0.05", "0.04"), "0.00014")
    clip = plan(("0.02", "0.04"), "0.00007")
    return dict(plans={0: dict(best=best, clip=clip, ray=ray, winner="ray"),
                       50: dict(best=best, clip=clip, ray=ray, winner="clip")},
                r=rates)


def shared_growth(point, tape):
    return fsum((float(1 - point["cost"]),
                 *(float(q) * r for q, r in zip(point["q"], tape["r"], strict=True))))


class TestEvaluate(unittest.TestCase):
    def test_equal_nominal_still_changes_growth(self):
        tape = row()
        result = evaluate(tape, 0)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["exposure"], 0.0)
        self.assertAlmostEqual(result["composition"], -0.0045)
        self.assertAlmostEqual(result["costs"], -0.00001)
        self.assertAlmostEqual(result["log_gap"], log(0.99986 / 1.00437))
        states = _measure_mode(tape, 0, shared_growth)
        self.assertTrue(states["same_volume_changed_q"])
        self.assertEqual(states["winner"], "ray")

    def test_control_comes_from_winner_at_requested_availability(self):
        result = evaluate(row(), 50)
        self.assertAlmostEqual(result["exposure"], -0.003)
        self.assertAlmostEqual(result["composition"], 0.009)
        self.assertAlmostEqual(result["costs"], -0.00007)
        self.assertAlmostEqual(result["log_gap"], log(0.99986 / 0.99393))

    def test_empty_control_assigns_all_stock_movement_to_exposure(self):
        tape = row()
        tape["plans"][0]["ray"] = plan(("0", "0"), "0.00010")
        tape["r"] = (0.2, 0.1)
        result = evaluate(tape, 0)
        self.assertAlmostEqual(result["exposure"], 0.014)
        self.assertEqual(result["composition"], 0.0)
        self.assertAlmostEqual(result["costs"], -0.00004)
        self.assertTrue(_measure_mode(tape, 0, shared_growth)["empty_control"])

    def test_stop_and_unknown_close_are_distinct(self):
        stop = evaluate({"plans": {0: None}}, 0)
        self.assertEqual(stop["status"], "STOP")
        self.assertTrue(all(v is None for key, v in stop.items() if key != "status"))
        missing = evaluate(row((None, -0.25)), 0)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIsNone(missing["log_gap"])
        with self.assertRaises(ValueError):
            evaluate(row(), True)

    def test_comparisons_keep_a_common_eligible_denominator(self):
        tape = row()
        stopped = dict(tape, plans={0: None, 50: tape["plans"][50]})
        tape_gain = row((0.2, 0.25))
        dated = [
            {"ready": True, "modes": {pct: _measure_mode(item, pct, shared_growth) for pct in (0, 50)}}
            for item in (tape, stopped, tape_gain)
        ]
        counts, _ = _partition(dated, "ALL", 0)
        self.assertEqual((counts["months"], counts["paired"], counts["stop"]), (3, 2, 1))
        self.assertEqual((counts["positive"], counts["negative"], counts["same_volume_changed_q"]), (1, 1, 2))
        sensitivity = _sensitivity(dated, Release(3, [], range(3)))
        self.assertEqual((sensitivity["paired"], sensitivity["stop_either"]), (2, 1))
        self.assertIsNone(sensitivity["means"]["log_gap_bp"])


class TestRelease(unittest.TestCase):
    def test_prior_public_mean_cannot_reveal_four_months(self):
        prior = [0.002 + i / 10_000 for i in range(80)]
        sparse = [b + (0.001 if i in (0, 6, 11, 16) else 0) for i, b in enumerate(prior)]
        gate = Release(80, [prior], range(80))
        self.assertIsNone(gate.mean(sparse, 80))
        dense = [(i / 100) ** 2 for i in range(80)]
        self.assertIsNotNone(gate.mean(dense, 80))
        changed = [0 if i in (5, 6, 7) else x for i, x in enumerate(dense)]
        self.assertIsNone(gate.mean(changed, 77))


    def test_release_masks_decomposition_in_every_format(self):
        concealed = 918273645
        hidden = ("simple_gap_bp", "exposure_bp", "composition_bp", "costs_bp")
        means = {"log_gap_bp": 1.25, "downside_gap_bp": 0.125, **dict.fromkeys(hidden, concealed)}
        item = dict(means=means, paired=270, stop=0, positive=6, negative=5, zero=259,
                    material_volume_up=11, volume_growth_win=6, volume_win_pct=54.545,
                    same_volume_changed_q=3, zero_control_positive_best=0)
        books = {book: {pct: {"ALL": item, "READY": item} for pct in ("0", "50")}
                 for book in ("H", "B", "M")}
        sensitivity = {book: dict(means=means, paired=270, stop_either=0) for book in books}
        subgroup = dict(means=dict(composition_bp=concealed, log_gap_bp=None),
                        paired=3, positive=0, negative=3, zero=0)
        result = dict(status="OK", books=books, sensitivity=sensitivity, b_same_volume=subgroup)
        with TemporaryDirectory() as work:
            output = Path(work)
            write(output, result)
            summary = json.loads((output / "summary.json").read_text())
            for modes in summary["books"].values():
                for windows in modes.values():
                    for group in windows.values():
                        self.assertEqual(group["means"]["log_gap_bp"], 1.25)
                        self.assertEqual(group["means"]["downside_gap_bp"], 0.125)
                        self.assertTrue(all(group["means"][key] is None for key in hidden))
            self.assertIsNone(summary["b_same_volume"]["means"]["composition_bp"])
            with (output / "comparison.csv").open(newline="") as stream:
                for group in csv.DictReader(stream):
                    self.assertTrue(all(group[key] == "UNKNOWN" for key in hidden))
            for file in output.iterdir():
                self.assertNotIn(str(concealed), file.read_text())
