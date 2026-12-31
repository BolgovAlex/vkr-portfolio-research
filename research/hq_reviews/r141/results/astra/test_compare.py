"""Вымышленные потери, в том числе ничья на границе хвоста"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r141.results.astra.api import compare
from r141.results.astra.run import checked, phase_counts
from r141.results.astra.report import disclosure


class TestComparison(unittest.TestCase):
    def test_tied_cutoff_reverses_conclusion(self):
        # В хвосте 1,25 наблюдения, равные потери делят 0,25
        x = (0.10, 0.10, 0.10, 0.60) + (0.0,) * 21
        y = (0.40, 0.20, 0.20, 0.0) + (0.0,) * 21
        result, wx, wy = checked(x, y)
        self.assertEqual(wy[:4], (0.8, 0.1, 0.1, 0.0))
        self.assertEqual(wx[:4], (1 / 15, 1 / 15, 1 / 15, 0.8))
        self.assertAlmostEqual(result["own"], 0.14)
        self.assertAlmostEqual(result["paired"], -0.26)
        self.assertAlmostEqual(result["reverse"], 0.50 - 0.8 / 15)
        self.assertAlmostEqual(result["overlap"], 0.2)
        swapped = compare(y, x)
        self.assertAlmostEqual(swapped["paired"], -result["reverse"])
        self.assertEqual(compare(x[::-1], y[::-1]), result)

    def test_gains_and_zero(self):
        x = (-0.1,) * 20
        result, _, _ = checked(x, x)
        self.assertEqual(result, dict(own=0, paired=0, reverse=0, overlap=1))
        self.assertAlmostEqual(compare(x, (-0.2,) * 20)["own"], 0.1)
        with self.assertRaises(ValueError):
            compare(x, (0.0,))
        with self.assertRaises(ValueError):
            compare((), ())

    def test_zero_is_not_switch(self):
        parts = [dict(own=i, paired=0, reverse=j) for i, j in ((-1, -1), (0, 1))]
        counts = phase_counts("test", parts, parts[0])
        self.assertEqual(counts["own_zero"], 1)
        self.assertEqual(counts["own_switch"], 0)
        self.assertEqual(counts["reverse_switch"], 1)

    def test_small_selection_difference_is_hidden(self):
        # Оба хвоста длинные, но расходятся всего на двух строках
        x = tuple(range(120))
        y = tuple(i + 0.5 for i in x)
        y = y[:113] + (114.5, 113.5) + y[115:]
        result, wx, wy = checked(x, y)
        row = disclosure("test", x, y, wx, wy, result, [])
        self.assertEqual(row["own_status"], "OK")
        self.assertEqual(row["paired_correction_support"], 2)
        for key in ("paired_pp", "paired_cross_pct", "paired_correction_pp",
                    "reverse_pp", "reverse_cross_pct", "reverse_correction_pp"):
            self.assertIsNone(row[key])
