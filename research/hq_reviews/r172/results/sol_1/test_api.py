from math import exp, nextafter
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import api
from api import _rare_differences, _suppress, _verdict, feed, paired
from run import HERE, main


def stats(mean, low, high, support=(5, 5, 5)):
    return dict(mean=mean, low=low, high=high, support=support)


def toy_rows():
    first = {"BH": 0.00046, "BM": 0.0012, "HM": -0.0002}
    for i in range(270):
        ready = (i + 1) * 205 // 270 > i * 205 // 270
        pairs = {}
        for pair, effect in first.items():
            left, right = feed.q(exp(effect if ready else 0)), feed.ONE
            pairs[pair] = dict(g=(left, right), amount=feed.q(".5") if ready else feed.ZERO,
                               d=feed.spread(left, right))
        yield dict(ready=ready, pairs=pairs)


class PairedTests(unittest.TestCase):
    def test_calendar_keeps_cash_months_and_changes_practical_result(self):
        result = paired(toy_rows())["BH"]
        self.assertEqual((result["months"], result["active"], result["wins"]), (270, 205, 205))
        self.assertEqual(result["blocks"]["6"]["mean"], 3.492593)
        self.assertEqual(result["active_mean"], 4.6)
        self.assertEqual(result["verdict"], "EQUIVALENT")
        active_only = 0.00046
        self.assertEqual(_verdict(stats(active_only, active_only, active_only)), "FIRST")

    def test_verdict_uses_raw_threshold_and_strict_bounds(self):
        delta = feed.DELTA
        below = nextafter(delta, 0)
        self.assertEqual(round(below * 10_000, 6), round(delta * 10_000, 6))
        self.assertEqual(_verdict(stats(delta, delta / 2, delta * 2)), "FIRST")
        self.assertEqual(_verdict(stats(below, delta / 2, delta * 2)), "UNCERTAIN")
        self.assertEqual(_verdict(stats(-delta, -delta * 2, -delta / 2)), "SECOND")
        self.assertEqual(_verdict(stats(0, -delta, delta / 2)), "UNCERTAIN")
        self.assertEqual(_verdict(stats(delta, delta / 2, delta * 2, (5, 4, 5))), "UNKNOWN")

    def test_rare_recoverable_residual_hides_both_mean_copies(self):
        keys = [(pair, "mean") for pair in feed.PAIRS]
        terms = dict(zip(keys, map(np.array, [[0.0016] * 4 + [0.0015] * 4,
                                             [0.002] * 8, [0.0005] * 8]), strict=True))
        self.assertEqual(_rare_differences(terms), set(keys))
        sample = {pair: dict(blocks={str(length): {"mean": 1} for length in (3, 6, 12)},
                             active_mean=2, verdict="FIRST") for pair in feed.PAIRS}
        _suppress(sample, _rare_differences(terms))
        self.assertTrue(all(row["verdict"] == "UNKNOWN" and row["active_mean"] is None
                            and all(value is None for value in row["blocks"].values())
                            for row in sample.values()))

    def test_cli_masks_missing_observation_and_invalid_arguments(self):
        private = "synthetic-token"
        cli = subprocess.run(
            [sys.executable, "-I", "-B", str(HERE / "run.py"), "--" + private],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(cli.returncode, 0)
        self.assertIn("STOP", cli.stderr)
        self.assertNotIn(private, cli.stderr)
        self.assertNotIn("Traceback", cli.stderr)
        with tempfile.TemporaryDirectory() as parent:
            out = Path(parent) / "new"
            with patch.object(feed, "panel", side_effect=ValueError("UNKNOWN - " + private)):
                with self.assertRaises(SystemExit) as exc:
                    main([str(HERE.parents[4]), str(out), private])
            self.assertEqual(str(exc.exception), "UNKNOWN - отсутствует обязательный исход")
            self.assertFalse(out.exists())

    def test_cli_masks_write_error(self):
        with tempfile.TemporaryDirectory() as parent:
            file_as_parent = Path(parent) / "synthetic-token"
            file_as_parent.touch()
            with patch.object(feed, "panel", return_value=()), patch.object(api, "paired", return_value={}):
                with self.assertRaises(SystemExit) as exc:
                    main([str(HERE.parents[4]), str(file_as_parent / "new"), "synthetic-data"])
            self.assertEqual(str(exc.exception), "STOP - не удалось записать новый результат")
