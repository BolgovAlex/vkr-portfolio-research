import hashlib
import itertools
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from count_c1 import (
    FROZEN_HASHES,
    count_vectors,
    geometry,
    group_counts,
    load_frozen,
    load_native,
)


def direct_count(groups, group_bounds, total_bounds, split):
    items = groups[0] + groups[1]
    group_cut = len(groups[0])
    counts = [0, 0, 0]
    for lots in itertools.product(*(range(cap + 1) for _, cap in items)):
        sums = [unit * price for unit, (price, _) in zip(lots, items, strict=True)]
        subtotals = (sum(sums[:group_cut]), sum(sums[group_cut:]))
        if any(
            not lower <= subtotal <= upper
            for subtotal, (lower, upper) in zip(subtotals, group_bounds, strict=True)
        ):
            continue
        total = sum(subtotals)
        if total_bounds[0] <= total <= total_bounds[1]:
            bucket = 0 if total < split else 1 if total == split else 2
            counts[bucket] += 1
    return tuple(counts)


class C1Tests(unittest.TestCase):
    def test_inclusive_bounds_and_multiple_vectors_per_nominal(self):
        groups = ([(1, 1), (1, 1)], [(1, 2), (3, 0)])
        self.assertEqual(group_counts(groups[0], (0, 2)), {0: 1, 1: 2, 2: 1})
        self.assertEqual(group_counts([], (0, 0)), {0: 1})
        self.assertEqual(
            count_vectors(groups, ((1, 2), (1, 2)), (2, 4), 3), ((2, 3, 1), (2, 2))
        )
        self.assertEqual(
            count_vectors(groups, ((1, 2), (1, 2)), (2, 4), 1)[0], (0, 0, 6)
        )
        self.assertEqual(
            count_vectors(groups, ((1, 2), (1, 2)), (2, 4), 5)[0], (6, 0, 0)
        )

    def test_geometry_uses_native_nominal_id_and_zero_lots_in_s(self):
        groups, budgets = geometry(
            {"a": 3, "x": 1, "z": 1}, {"a": 2, "x": 7, "z": 6}, {"a": 3}
        )
        self.assertEqual(groups, ([(2, 3)], [(6, 1), (7, 0)]))
        self.assertEqual(budgets, [6, 0])

    def test_direct_oracle_on_500_small_tasks(self):
        rng = random.Random(37)
        for case in range(500):
            groups = tuple(
                [
                    (rng.randint(1, 8), rng.randint(0, 3))
                    for _ in range(rng.randint(0, 4))
                ]
                for _ in range(2)
            )
            group_bounds = tuple(
                tuple(sorted(rng.sample(range(21), 2))) for _ in range(2)
            )
            total_bounds = tuple(sorted(rng.sample(range(41), 2)))
            split = rng.randint(0, 40)
            with self.subTest(case=case):
                self.assertEqual(
                    count_vectors(groups, group_bounds, total_bounds, split)[0],
                    direct_count(groups, group_bounds, total_bounds, split),
                )

    def test_counts_beyond_64_bits(self):
        groups = ([(1, 1)] * 70, [(1, 1)] * 70)
        parts, sizes = count_vectors(groups, ((0, 70), (0, 70)), (0, 140), 0)
        self.assertEqual(parts, (0, 1, 2**140 - 1))
        self.assertEqual(sizes, (71, 71))

    def test_native_wire_format(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "native.json"
            path.write_text(json.dumps([["a", 1], ["z", 10]]), encoding="utf-8")
            self.assertEqual(load_native(path)[0], {"a": 1, "z": 10})
            for rows in (
                [["a", True]],
                [["a", 0]],
                [["a", 1.0]],
                [["a", 1], ["a", 2]],
                [["z", 1], ["a", 2]],
            ):
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    path.write_text(json.dumps(rows), encoding="utf-8")
                    load_native(path)

    def test_all_frozen_hashes_precede_parsing(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            raw = b"not valid JSON"
            expected = dict.fromkeys(FROZEN_HASHES, hashlib.sha256(raw).hexdigest())
            for name in expected:
                (path / name).write_bytes(raw)
            (path / "result.json").write_bytes(b"changed")
            with (
                patch("count_c1.FROZEN_HASHES", expected),
                self.assertRaisesRegex(ValueError, "result.json: SHA-256"),
            ):
                load_frozen(path)


if __name__ == "__main__":
    unittest.main()
