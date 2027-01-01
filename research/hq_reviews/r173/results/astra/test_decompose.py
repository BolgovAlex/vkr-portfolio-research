import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from math import fsum, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r173 import feed
from r173.results.astra import api, run


def synthetic():
    rows = []
    for i in range(270):
        row = dict(day=i, ready=i < 205, choices=None, fit=None, pair={})
        if 25 <= i < 205:
            # Три равные группы с прежней ошибкой 4, -1, 4 б.п.
            group = (i - 25) // 60
            pred = dict(ZERO=0, MEAN=0.0002, RAW_H=0.0001, RAW_B=0.0005,
                        CAL_H=0.0003, CAL_HB=0.0004 if group < 2 else 0.0003)
            row.update(
                fit=dict(pred=pred, used_b=i < 175),
                pair=dict(d=0.0002 if group == 1 else 0.0007),
                choices=dict(CAL_H="B", CAL_HB="B", H="H"),
            )
        rows.append(row)
    return rows


class TestDecompose(unittest.TestCase):
    def test_denominator_includes_unchanged(self):
        # Решение совпадает всегда, выигрыши по группам 7, -3, 0
        self.assertEqual(api.decompose(synthetic()), dict(
            months=270, active=205, evaluated=180, picks_b=180,
            extra_active=150, improved=60, worse=60,
            cross=2.0, penalty=0.666667, gain=1.333333,
        ))

    def test_copy_and_affine_duplicate(self):
        h = [-2, 2] * 12
        u = [x / 2 for x in h]
        for b in (h, [3 + 2 * x for x in h]):
            mean = fsum(b) / len(b)
            gamma = fsum(t * (x - mean) for t, x in zip(u, b)) / fsum(t*t for t in u)
            v = [x - mean - gamma * t for t, x in zip(u, b)]
            self.assertEqual(v, [0] * len(h))
            pred = dict(CAL_H=0.25, CAL_HB=0.25 + v[0])
            fit = dict(pred=pred, used_b=False)
            self.assertEqual(api._terms(0.5, fit), ((0, 0, 0), False, False))
            pred["CAL_HB"] = 0.5
            with self.assertRaises(ValueError):
                api._terms(0.5, fit)

    def test_overshoot_and_strict_boundary(self):
        for pred, expected in [(0.375, (False, False)),
                               (nextafter(0.375, 0), (True, False)),
                               (nextafter(0.375, 1), (False, True))]:
            fit = dict(used_b=True, pred=dict(CAL_H=0.125, CAL_HB=pred))
            values, better, worse = api._terms(0.25, fit)
            self.assertEqual((better, worse), expected)
            self.assertEqual(values[2], 0.125**2 - (0.25 - pred)**2)

    def test_suppress_recoverable_contribution(self):
        cols = dict(cross=[3e-8] * 10, penalty=[1e-8] * 10, gain=[2e-8] * 10)
        other = [0.0] * 4 + [3e-8 + 1e-11] * 6
        self.assertEqual(api._public(cols, [other]), dict.fromkeys(cols))
        cols["gain"] = [2e-8] * 4 + [0.0] * 6
        cols["cross"] = [3e-8] * 4 + [1e-8] * 6
        self.assertEqual(api._public(cols, []), dict.fromkeys(cols))

    def test_missing_outcome_and_protected_cli(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            args = [Path(__file__).resolve().parents[5], out, Path(tmp)]
            rows = synthetic()
            rows[25]["pair"]["d"] = None
            for expected in ("UNKNOWN", "STOP"):
                stream = io.StringIO()
                if expected == "STOP":
                    out.mkdir()
                with patch.object(feed, "panel", return_value=rows) as panel:
                    with redirect_stderr(stream), redirect_stdout(stream):
                        self.assertEqual(run.cli(args), 1)
                    self.assertEqual(stream.getvalue(), expected + "\n")
                    self.assertEqual(panel.call_count, int(expected == "UNKNOWN"))
            self.assertFalse(any(out.iterdir()))
