import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction as Q
from math import fsum, log
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r172 import feed
from r172.results.astra import api, run


def synthetic():
    rows = []
    for i in range(270):
        pairs = {k: feed.empty() for k in feed.PAIRS}
        if i < 200:
            x, y = (Q(6, 5), Q(4, 5)) if i % 2 == 0 else (Q(4, 5), Q(6, 5))
            pred = dict(H=0.0, B=(1 if i % 2 == 0 else -1) * log(1.5) / 2)
            pairs["BH"].update(g=(x, y), amount=Q(1, 2), d=feed.spread(x, y), pred=pred)
        rows.append(dict(day=i, ready=i < 205, pairs=pairs))
    return rows


class TestMixture(unittest.TestCase):
    def test_calendar_and_forecasts(self):
        ans = api.mixture(synthetic())
        bh = ans["BH"]
        self.assertEqual(set(ans), set(feed.PAIRS))
        self.assertEqual((bh["wins"], bh["losses"], bh["active"]), (100, 100, 205))
        self.assertEqual(bh["interior"], "YES")
        # Сто пар с произведением концов 24/25 и единичной серединой
        for key in ("half_first", "half_second", "jensen"):
            self.assertEqual(bh[key], round(10_000 * 100 * log(25 / 24) / 270, 6))
        h = 10**8 * 200 * log(1.5) ** 2 / 205
        self.assertEqual(bh["mse_h"], round(h, 6))
        self.assertEqual(bh["mse_b"], round(h / 4, 6))
        self.assertEqual(bh["mse_gain"], round(3 * h / 4, 6))
        self.assertEqual(ans["BM"]["interior"], "UNKNOWN")
        self.assertIsNone(ans["BM"]["jensen"])

    def test_exact_endpoint(self):
        one = Q(1)
        self.assertEqual(api._interior([(one, one)]), "NO")
        for shift, expected in [(0, "NO"), (Q(1, 10**30), "YES")]:
            g = [(Q(3, 2), one), (Q(1, 2) + shift, one)]
            self.assertEqual(api._interior(g), expected)
            self.assertEqual(api._interior([(y, x) for x, y in g]), expected)

    def test_midpoint_loses_despite_interior(self):
        g = [(Q(3, 2), Q(1)), (Q(11, 20), Q(1))]
        self.assertEqual(api._interior(g), "YES")
        half = api._half([dict(g=t, d=feed.spread(*t)) for t in g])
        self.assertLess(fsum(half["half_second"]), 0)
        self.assertGreater(fsum(half["jensen"]), 0)

    def test_rare_difference_before_scaling(self):
        h = [0.002] * 10
        b = [0.001] * 4 + [0.00200001] * 6
        cols = api._errors([dict(d=0, pred=dict(H=x, B=y)) for x, y in zip(h, b)])
        self.assertEqual(feed.support(cols["mse_gain"]), 4)
        self.assertEqual(api._publish(cols, 10**8, []), dict.fromkeys(cols))
        prior = [[0.003] * 4 + [0.002] * 6]
        self.assertIsNone(api._publish({"half_first": h}, 10**4, prior)["half_first"])

    def test_hidden_input_failure_and_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            args = [Path(__file__).resolve().parents[5], out, Path(tmp)]
            for expected in ("UNKNOWN", "STOP"):
                stream = io.StringIO()
                if expected == "STOP":
                    out.mkdir()
                with patch.object(feed, "panel", side_effect=ValueError("UNKNOWN - secret")) as read:
                    with redirect_stderr(stream), redirect_stdout(stream):
                        self.assertEqual(run.cli(args), 1)
                    self.assertEqual(stream.getvalue(), expected + "\n")
                    self.assertEqual(read.call_count, int(expected == "UNKNOWN"))
            self.assertFalse(any(out.iterdir()))
