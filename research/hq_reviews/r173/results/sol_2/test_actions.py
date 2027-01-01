from fractions import Fraction as Q
from math import fsum, log, nextafter
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r173 import feed
from r173.results.sol_2 import app
from r173.results.sol_2.api import MissingOutcome, _safe_to_add, _verdict, actions


def sample_rows():
    rows = []
    for i in range(270):
        day = f"{2100 + i // 12:04d}-{1 + i % 12:02d}-01"
        if i % 3 == 0:
            rows.append({"day": day, "ready": i < 75, "fit": None, "choices": None})
            continue
        forecast_h = 0.01 if i % 5 in (2, 3) else feed.EPS
        forecast_hb = 0.01 if i % 5 in (1, 2) else feed.EPS
        choices = {"CAL_H": feed.choose(forecast_h), "CAL_HB": feed.choose(forecast_hb), "H": "H"}
        fee = Q(1, 2000)
        right = Q("0.995")
        left = right + Q((i % 23) - 11, 1000)
        pair = {"fee": fee, "g": (left, right), "d": feed.previous.spread(left, right)}
        rows.append({"day": day, "ready": True, "fit": {"pred": {
            "CAL_H": forecast_h, "CAL_HB": forecast_hb,
        }}, "choices": choices, "pair": pair})
    return rows


class ActionsTests(unittest.TestCase):
    def test_calendar_mean_and_fixed_decisions(self):
        rows = sample_rows()
        result = actions(iter(rows))
        self.assertEqual((result["months"], result["active"], result["evaluated"]), (270, 205, 180))
        for key in feed.DECISIONS:
            to_b = to_h = 0
            net, gross = [], []
            for row in rows:
                if row["fit"] is None:
                    net.append(None)
                    gross.append(None)
                    continue
                choices = row["choices"]
                direction = 0 if choices[key] == choices["CAL_HB"] else (
                    1 if choices["CAL_HB"] == "B" else -1
                )
                to_b += int(direction == 1)
                to_h += int(direction == -1)
                b, h = row["pair"]["g"]
                fee = row["pair"]["fee"]
                net.append(direction * log(float(b / h)))
                gross.append(direction * log(float((b + fee) / (h + fee))))
            got = result["controls"][key]
            self.assertEqual((got["switches"], got["to_b"], got["to_h"]), (to_b + to_h, to_b, to_h))
            self.assertEqual(got["net"], feed.estimate(net, 12, 10_000))
            expected = round(10_000 * fsum(x for x in gross if x is not None) / 180, 6)
            self.assertEqual(got["gross"], expected)
        self.assertEqual(result["verdict"], "UNCONFIRMED")

    def test_threshold_unchanged_choice_and_economic_comparison(self):
        self.assertEqual(app.EPS, feed.EPS)
        tie, effects = app.exercise(0.0, feed.EPS)
        self.assertEqual(tie, {"CAL_H": "H", "CAL_HB": "H", "H": "H"})
        self.assertEqual(effects["CAL_H"], (0, 0))
        changed, effects = app.exercise(0.0, nextafter(feed.EPS, float("inf")))
        self.assertEqual(changed["CAL_HB"], "B")
        self.assertGreater(effects["CAL_H"][1], effects["CAL_H"][0])
        same_b, effects = app.exercise(0.01, 0.02)
        self.assertEqual(same_b["CAL_HB"], same_b["CAL_H"])
        self.assertEqual(effects["CAL_H"], (0, 0))

    def test_boundary_and_rare_reconstructed_difference(self):
        at = {"mean": feed.DELTA, "low": 1e-8}
        self.assertEqual(_verdict({"H": at, "CAL_H": at}), "PASS")
        self.assertEqual(_verdict({"H": at, "CAL_H": at | {"low": 0.0}}), "UNCONFIRMED")
        self.assertEqual(_verdict({"H": at, "CAL_H": None}), "UNKNOWN")
        before = np.linspace(0.001, 0.002, 270)
        after = before + np.array([0.00001] * 4 + [1e-11] * 266)
        self.assertTrue(feed.exposed(before))
        self.assertTrue(feed.exposed(after))
        self.assertFalse(_safe_to_add([after], [before]))

    def test_missing_outcome_at_unchanged_choice(self):
        rows = sample_rows()
        row = next(r for r in rows if r["choices"] == {"CAL_H": "H", "CAL_HB": "H", "H": "H"})
        row["pair"]["d"] = None
        with self.assertRaises(MissingOutcome):
            actions(rows)
