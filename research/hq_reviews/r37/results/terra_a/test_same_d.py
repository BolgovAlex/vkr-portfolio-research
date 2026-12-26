"""Постфактум проверка неоднозначности личного порога при одинаковом D"""

import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader

ROOT = Path(__file__).resolve().parents[5]


def find_mixed_personal_d(positions, scenario):
    """Найти проходящий и нарушающий личный порог векторы с одинаковым D"""
    positions = sorted(positions, key=lambda row: row["security_id"])
    if any(row["needs"][scenario] is None or row["needs"][scenario] > row["Q"] for row in positions):
        return {"status": "NO_PERSONAL_PASS"}
    cut = len(positions) // 2
    left, right = positions[:cut], positions[cut:]
    right_by_d = {}
    for vector in itertools.product(*(range(row["Q"] + 1) for row in right)):
        d = sum(k * row["S"] for k, row in zip(vector, right))
        bad = any(k < row["needs"][scenario] for k, row in zip(vector, right))
        entry = right_by_d.setdefault(d, {"any": vector, "bad": None})
        if bad and entry["bad"] is None:
            entry["bad"] = vector
    for passing in itertools.product(*(range(row["needs"][scenario], row["Q"] + 1) for row in positions)):
        target = sum(k * row["S"] for k, row in zip(passing, positions))
        for left_vector in itertools.product(*(range(row["Q"] + 1) for row in left)):
            d_left = sum(k * row["S"] for k, row in zip(left_vector, left))
            entry = right_by_d.get(target - d_left)
            if entry is None:
                continue
            left_bad = any(k < row["needs"][scenario] for k, row in zip(left_vector, left))
            right_vector = entry["any"] if left_bad else entry["bad"]
            if right_vector is not None:
                return {"status": "FOUND", "D_cents": target, "passing": passing,
                        "violating": left_vector + right_vector}
    return {"status": "NO_PAIR"}


def row(identity, q, mark, need):
    return {"security_id": identity, "Q": q, "S": mark, "needs": {"AT": need}}


class SameDTests(unittest.TestCase):
    def test_synthetic_same_d_can_hide_personal_violation(self):
        rows = [row("A", 1, 10000, 1), row("B", 1, 10000, 0)]
        result = find_mixed_personal_d(rows, "AT")
        self.assertEqual((result["status"], result["D_cents"], result["passing"], result["violating"]),
                         ("FOUND", 10000, (1, 0), (0, 1)))

    def test_no_pair_and_no_pass_are_distinct(self):
        self.assertEqual(find_mixed_personal_d([row("A", 1, 100, 1)], "AT")["status"], "NO_PAIR")
        self.assertEqual(find_mixed_personal_d([row("A", 1, 100, None)], "AT")["status"], "NO_PERSONAL_PASS")

    def test_posthoc_nine_fixed_cases_have_no_mixed_personal_status_at_same_d(self):
        positions, _, _, _, _ = loader.read_inputs(ROOT)
        checked = {}
        for model in ("H", "B", "M"):
            rows = [row for row in positions if row["model"] == model]
            for scenario in ("AT", "BELOW", "ABOVE"):
                checked[(model, scenario)] = find_mixed_personal_d(rows, scenario)["status"]
        self.assertEqual(len(checked), 9)
        self.assertEqual(set(checked.values()), {"NO_PAIR"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
