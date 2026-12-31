from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class Output(unittest.TestCase):
    def test_examples(self):
        d = joint.P / "results/sol_4/examples"
        partial = joint.file_result(d / "partial.json")
        refusal = joint.file_result(d / "refusal.json")
        self.assertEqual(partial["status"], "ORDERS")
        self.assertTrue(
            any(r["target"] is None and r["signed_order"] == 0 for r in partial["rows"])
        )
        self.assertEqual(refusal["status"], "STOP")
        self.assertNotIn("rows", refusal)

    def test_combined_disclosure(self):
        rows = []
        for i, k in enumerate((1, 2, 3, 4, 5, 7)):
            w = [0.06, 0.07, 0.07] if i == 5 else [0] * 3
            s = joint.feed.candidate(
                [0.01, k / 100, 0, 0, 0],
                0,
                [0.01, k / 100, *w],
                [None, 100, 100, 100, 100],
            )
            cols = joint.inspect(s)[3]
            rows.append((cols[0], cols[4], cols[14]))
        self.assertEqual(
            sum(r[0] - r[1] - r[2] for r in rows) * joint.feed.V, joint.F("40.02")
        )
        with self.assertRaises(ValueError):
            joint.protect(rows, rows)
        with self.assertRaises(ValueError):
            joint.protect(rows * 1 + rows[:5] * 10, rows * 1 + rows[:5] * 10)

    def test_empty(self):
        s = joint.feed.candidate((0,), 0, (0.01,), (None,))
        orders, _, _, _ = joint.inspect(s)
        self.assertEqual(orders["lock"]["status"], "EMPTY")
        self.assertEqual(orders["complete"]["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
