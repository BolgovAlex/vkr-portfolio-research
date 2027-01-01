from contextlib import redirect_stdout
from io import StringIO
import json
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from api import BLOCKS, UnknownClose, feed, growth
from disclosure import Release
from run import _gain_test, _loss_test, _public_effects, block_indices, main


def example(*, cash=False, reverse=False, missing=False):
    if cash:
        holdings = shifted = ()
        actual = ()
    else:
        holdings, shifted = (.08, .02, 0), (.07, .03, 0)
        actual = (None if missing else 0.0, .001, None)
    a, b = (holdings, shifted) if reverse else (shifted, holdings)
    row = dict(c=holdings, e=.4 if cash else 0.0, t=feed.RATE, actual=actual, ready=not cash,
               weights={"joint": a, **dict.fromkeys(feed.CONTROLS, b)})
    row["net"] = {rule: feed.mark(feed.package(row, rule), actual)["growth"] for rule in feed.RULES}
    return row


class GrowthTest(unittest.TestCase):
    def test_calendar_mean_includes_identical_exits_and_commission(self):
        rows = (example(),) * 7 + (example(reverse=True),) * 2 + (example(cash=True),) * 261
        result = growth(rows)
        expected = 5 * log(1.00001 / 1.00002) / 270
        self.assertEqual(set(result), {"effects", "price"})
        for control in feed.CONTROLS:
            for block in BLOCKS:
                estimate = result["effects"][control][str(block)]
                self.assertEqual(estimate["n"], 270)
                self.assertAlmostEqual(estimate["mean"], expected, places=14)
                self.assertEqual(estimate["support"][0], 9)
            self.assertEqual(result["price"][control], {"lost": 7, "saved": 2})
        self.assertLess(rows[-1]["net"]["joint"], 0)

    def test_missing_held_outcome_stops_the_estimate(self):
        good = example()
        self.assertTrue(all(value is not None for value in good["net"].values()))
        rows = (good,) * 269 + (example(missing=True),)
        with self.assertRaises(UnknownClose):
            growth(rows)

    def test_shared_missing_outcome_becomes_unknown_in_cli(self):
        root = Path(feed.__file__).resolve().parents[3]
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            target = Path(folder) / "out"
            with patch("run.feed.panel", side_effect=ValueError("UNKNOWN исход")) as panel:
                self.assertEqual(main(root, target, Path("fake")), 1)
            panel.assert_called_once_with(Path("fake"), with_close=True)
            result = json.loads((target / "summary.json").read_text())
            self.assertEqual((result["status"], result["result"]), ("UNKNOWN", {}))

    def test_both_growth_thresholds_are_strict_where_required(self):
        delta = feed.DELTA
        self.assertEqual(_loss_test({"low": -delta}), "не установлена")
        self.assertEqual(_loss_test({"low": -delta / 2}), "подтверждена")
        self.assertEqual(_gain_test({"mean": delta, "low": 0.0}), "не установлено")
        self.assertEqual(_gain_test({"mean": delta, "low": delta / 2}), "подтверждено")
        self.assertEqual(_gain_test(None), "UNKNOWN")


class DisclosureTest(unittest.TestCase):
    def test_sparse_complement_from_two_previous_estimates_is_suppressed(self):
        first = np.arange(1, 81, dtype=float) / 1000
        second = np.sin(np.arange(80)) / 500
        almost_sum = first + second
        almost_sum[[3, 10, 29, 59]] += .002
        release = Release(80, prior=(first, second))
        self.assertFalse(release.allow(almost_sum))
        self.assertTrue(release.allow(first + second))

    def test_rare_effects_and_recoverable_differences_stay_hidden(self):
        base = np.sin(np.arange(270)) / 500
        rare = np.zeros(270)
        rare[:4] = [.002, .003, -.004, .005]
        other = np.cos(np.arange(270)) / 500
        values = dict(robust=base, half=base + rare, full=other, hist=rare)
        effects = {k: {"6": feed.interval(v, 6)} for k, v in values.items()}
        result = _public_effects(values, effects, {6: block_indices(270, 6)}, ())
        self.assertIsNotNone(result["robust"]["6"])
        self.assertIsNotNone(result["full"]["6"])
        self.assertIsNone(result["half"]["6"])
        self.assertIsNone(result["hist"]["6"])


if __name__ == "__main__":
    unittest.main()
