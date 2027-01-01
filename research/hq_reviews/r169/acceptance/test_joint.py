"""Учебный пример, граница времени и подавление редких эффектов"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import protected, inputs
from r169.results.sol_2.app import EXAMPLE, quote


class TestHQ(unittest.TestCase):
    def test_decision(self):
        p = quote(EXAMPLE)["plans"]
        self.assertEqual(p["MAX"]["scale_percent"], "49.96")
        self.assertEqual(p["ROBUST"]["scale_percent"], "43.13")
        self.assertRaises(ValueError, quote, dict(EXAMPLE, cash="0"))

    def test_scope(self):
        rows = [dict(books={"H": dict(actual_loss=1, t=0)})]
        self.assertEqual(inputs(rows)[0]["books"]["H"], dict(t=0))
        self.assertIsNone(protected([0.01] * 4 + [0] * 201))
        self.assertIsNotNone(protected([0.01] * 5 + [0] * 200))


if __name__ == "__main__":
    unittest.main()
