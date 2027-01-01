from contextlib import redirect_stdout
from fractions import Fraction as Q
from io import StringIO
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r173 import feed
from api import _prefixes, _publish, _ratio_limits, slippage
from run import main


def pair(v, g):
    amount = sum(v[0], feed.ZERO)
    fee = feed.F * amount
    return dict(v=v, g=g, amount=amount, fee=fee, cash=1 - amount - fee, d=feed.previous.spread(*g))


def row(i, pair, chosen="B", control="H", fit=True):
    return {
        "day": f"1700-{i:02}-01",
        "ready": fit,
        "pair": pair,
        "fit": {} if fit else None,
        "choices": dict(CAL_HB=chosen, CAL_H=control, H="H") if fit else None,
    }


def brute_ratios(v, g, charge):
    return [
        (g[0] - charge * sum(x for x, bit in zip(v[0], bits, strict=True) if bit))
        / (g[1] - charge * sum(x for x, bit in zip(v[1], bits, strict=True) if bit))
        for bits in product((False, True), repeat=len(v[0]))
    ]


class SlippageTest(unittest.TestCase):
    def setUp(self):
        self.v = ((Q("0.3"), Q("0.1")), (Q("0.2"), Q("0.2")))
        self.g = (Q("1.02"), Q(1))

    def test_exact_ratio_sort_with_zeros_and_ties(self):
        v = tuple(tuple(Q(x) for x in side) for side in (
            ("0.24", "0.15", "0.05", "0.05", "0", "0.045", "0"),
            ("0.2", "0.1", "0.1", "0", "0.105", "0.03", "0"),
        ))
        g = (Q("1.3"), Q(1))
        charge = (1 + feed.F) * Q("0.01")
        brute = brute_ratios(v, g, charge)
        self.assertEqual(_ratio_limits(g, _prefixes(*v), sum(v[0]), charge), (min(brute), max(brute)))

    def test_calendar_keeps_unchanged_decisions_in_the_mean(self):
        p = pair(self.v, self.g)
        rows = [row(i, p) for i in range(1, 6)] + [row(6, p, "H"), row(7, p, fit=False)]
        result = slippage(iter(rows))
        self.assertEqual([result[k] for k in ("months", "active", "evaluated", "picks_b")], [7, 6, 6, 5])
        charge = (1 + feed.F) * Q("0.01")
        brute = brute_ratios(self.v, self.g, charge)
        for ctrl in feed.DECISIONS:
            cell = result["controls"][ctrl]["100"]
            self.assertEqual([cell[k] for k in ("funded", "retained")], [6, 5])
            self.assertEqual(cell["lower"], round(10000 * feed.previous.spread(min(brute), 1) * 5 / 6, 6))
            self.assertEqual(cell["upper"], round(10000 * feed.previous.spread(max(brute), 1) * 5 / 6, 6))

    def test_exact_touch_breaks_strict_retention(self):
        charge = (1 + feed.F) * Q("0.01")
        p = pair(self.v, (1 + charge / 10, Q(1)))
        result = slippage([row(1, p)])["controls"]["H"]
        self.assertEqual(result["10"]["retained"], 1)
        self.assertEqual(result["100"]["retained"], 0)

    def test_unfunded_month_blocks_whole_mean(self):
        p = pair(self.v, self.g)
        limit = 1 / ((1 + feed.F) * (1 + Q("0.01")))
        v = ((limit,), (limit,))
        rows = [row(i, p) for i in range(1, 6)] + [row(6, pair(v, self.g))]
        self.assertEqual(slippage(rows)["controls"]["H"]["100"]["funded"], 6)
        over = limit + Q(1, 10**12)
        rows[-1] = row(6, pair(((over,), (over,)), self.g))
        cell = slippage(rows)["controls"]["H"]["100"]
        self.assertEqual(cell["funded"], 5)
        self.assertIsNone(cell["lower"])
        self.assertIsNone(cell["upper"])

    def test_sparse_width_and_cross_control_difference_are_suppressed(self):
        base = {name: [0.008] * 5 for name in feed.DECISIONS}
        gross = {name: [0.007] * 5 for name in feed.DECISIONS}
        controls = {name: {"10": dict(lower=None, upper=None, funded=5)} for name in feed.DECISIONS}
        _publish(controls, {("CAL_H", "10"): ([0.01] * 5, [0.012] + [0.01] * 4)}, base, gross, 5)
        self.assertIsNone(controls["CAL_H"]["10"]["lower"])
        bounds = {
            ("CAL_H", "10"): ([0.01] * 5, [0.012] * 5),
            ("H", "10"): ([0.009] + [0.01] * 4, [0.013] + [0.012] * 4),
        }
        _publish(controls, bounds, base, gross, 5)
        self.assertTrue(all(c["10"]["lower"] is None and c["10"]["upper"] is None for c in controls.values()))

    def test_sparse_shift_of_the_midpoint_is_suppressed(self):
        controls = {"H": {"10": dict(lower=None, upper=None, funded=5)}}
        bounds = {("H", "10"): ([0.01] * 5, [0.031] + [0.03] * 4)}
        _publish(controls, bounds, {"H": [0.02] * 5}, {"H": [0.019] * 5}, 5)
        self.assertEqual(controls["H"]["10"], dict(lower=None, upper=None, funded=5))

    def test_cli_errors_are_opaque_and_an_existing_output_is_preserved(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "new"
            stdout = StringIO()
            with patch("run._calculate", side_effect=OSError("private-marker")), redirect_stdout(stdout):
                self.assertEqual(main(root, out, root), 1)
            text = (out / "summary.json").read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["result"]["status"], "STOP")
            self.assertNotIn("private-marker", text)
            with redirect_stdout(stdout):
                self.assertEqual(main(root, out, root), 1)
            self.assertEqual((out / "summary.json").read_text(encoding="utf-8"), text)
            self.assertEqual(stdout.getvalue(), "STOP\nSTOP\n")

    def test_cli_missing_outcome_and_write_failure(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "unknown"
            stdout = StringIO()
            with patch("run._calculate", side_effect=ValueError("UNKNOWN - изменение позиции")):
                with redirect_stdout(stdout):
                    self.assertEqual(main(root, out, root), 1)
            self.assertEqual(json.loads((out / "summary.json").read_text())["result"]["status"], "UNKNOWN")
            with patch("run._calculate", return_value={"controls": {}}):
                with patch.object(Path, "open", side_effect=OSError("private-marker")), redirect_stdout(stdout):
                    self.assertEqual(main(root, root / "write", root), 1)
            self.assertEqual(stdout.getvalue(), "UNKNOWN\nSTOP\n")


if __name__ == "__main__":
    unittest.main()
