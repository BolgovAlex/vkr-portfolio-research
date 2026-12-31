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

    def test_empty(self):
        s = joint.feed.candidate((0,), 0, (0.01,), (None,))
        orders, _, _ = joint.inspect(s)
        self.assertEqual(orders["lock"]["status"], "EMPTY")
        self.assertEqual(orders["complete"]["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
