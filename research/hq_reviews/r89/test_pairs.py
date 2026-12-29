import hashlib
import os
import struct
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, os.fspath(Path(__file__).parent))
import pairs


def digest(rows):
    return hashlib.sha256(b"".join(struct.pack("<16d", *row) for row in rows)).hexdigest()


class Paired(unittest.TestCase):
    def test_equal(self):
        rows = [[0.0] * 16] * 60
        scores = pairs.summaries(rows, digest(rows))
        self.assertEqual(len(scores), 120)
        self.assertEqual(scores[1, 2], [0, 60, 60, Fraction(0)])

    def test_swap(self):
        rows = [[0.25, -0.25] + [0.0] * 14] * 40 + [[0.0] * 16] * 20
        self.assertEqual(pairs.summaries(rows, digest(rows))[1, 2], [40, 20, 100, Fraction(1, 3)])
        revised = [[x[1], x[0], *x[2:]] for x in rows]
        self.assertEqual(pairs.summaries(revised, digest(revised))[1, 2], [0, 20, 20, Fraction(-1, 3)])
        with self.assertRaises(ValueError):
            pairs.summaries(revised, digest(rows))

    def test_invalid(self):
        for rows in (
            [[0.0] * 16] * 59,
            [[0.0] * 15] * 60,
            [[float("nan")] * 16] * 60,
            [[-1.001] * 16] * 60,
        ):
            with self.assertRaises(ValueError):
                pairs.summaries(rows, "")

    def test_key(self):
        with self.assertRaises(ValueError):
            pairs.unique([{"key": "a"}] * 2, "key")
