from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import api
from api import _rare_differences, _suppress, _verdict, accuracy, feed
from run import HERE, main


def toy_rows():
    pred = dict(ZERO=0.0, MEAN=0.002, RAW_H=0.005, RAW_B=-0.005, CAL_H=0.004, CAL_HB=0.009)
    for i in range(270):
        evaluated = i % 3 != 0
        ready = evaluated or i < 75
        pair = {"d": 0.01 + 0.002 * (i % 5), "pred": {"H": pred["RAW_H"], "B": pred["RAW_B"]}}
        yield dict(
            ready=ready, fit={"pred": pred} if evaluated else None,
            choices={"CAL_HB": "B", "CAL_H": "B", "H": "H"} if evaluated else None,
            pair=pair if ready else {},
        )


class AccuracyTests(unittest.TestCase):
    def test_calendar_mask_and_equal_decisions_keep_the_same_denominator(self):
        result = accuracy(toy_rows())
        self.assertEqual((result["months"], result["active"], result["evaluated"], result["picks_b"]),
                         (270, 205, 180, 180))
        self.assertEqual(result["mse"]["CAL_HB"], 3300.0)
        self.assertEqual(result["gains"]["CAL_H"]["12"]["mean"], 7500.0)
        self.assertEqual(result["gains"]["MEAN"]["12"]["mean"], 11900.0)
        self.assertEqual(result["verdict"], "PASS")

    def test_zero_endpoint_fails_before_rounding(self):
        gains = {control: {"12": {"low": 0.0}} for control in feed.CONTROLS}
        raw = {control: {"low": 1e-16} for control in feed.CONTROLS}
        self.assertEqual(_verdict(gains, raw), "PASS")
        raw["MEAN"]["low"] = 0.0
        self.assertEqual(_verdict(gains, raw), "UNCONFIRMED")
        gains["CAL_H"]["12"] = None
        self.assertEqual(_verdict(gains, raw), "UNKNOWN")

    def test_rare_difference_and_recoverable_means_are_suppressed(self):
        a, b = ("CAL_H", "mse"), ("CAL_HB", "mse")
        terms = {a: np.array([0.03] * 8), b: np.array([0.01] * 4 + [0.03] * 4)}
        self.assertEqual(_rare_differences(terms), {a, b})
        mse = dict.fromkeys(feed.MODELS, 1.0)
        gains = {control: {"12": {"mean": 1.0}} for control in feed.CONTROLS}
        _suppress(mse, gains, _rare_differences(terms))
        self.assertTrue(all(mse[k] is None for k in ("CAL_H", "CAL_HB", "MEAN")))
        self.assertEqual(mse["ZERO"], 1.0)
        self.assertIsNotNone(gains["MEAN"]["12"])

    def test_cli_masks_missing_outcome_and_invalid_arguments(self):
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
            self.assertEqual(str(exc.exception), "UNKNOWN - пропущен обязательный исход")
            self.assertFalse(out.exists())

    def test_cli_masks_write_error(self):
        with tempfile.TemporaryDirectory() as parent:
            file_as_parent = Path(parent) / "synthetic-token"
            file_as_parent.touch()
            with patch.object(feed, "panel", return_value=()), patch.object(api, "accuracy", return_value={}):
                with self.assertRaises(SystemExit) as exc:
                    main([str(HERE.parents[4]), str(file_as_parent / "new"), "synthetic-data"])
            self.assertEqual(str(exc.exception), "STOP - не удалось записать новый результат")
