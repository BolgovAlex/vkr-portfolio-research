from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class Test(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(joint.grid(20, 4, 5, 0), "NO_SPACE")
        self.assertEqual(joint.grid(20, 4, 4, 1), "UNKNOWN")
        self.assertEqual(joint.grid(1, 6, 0, 1), "NO_SPACE")

    def test_missing_does_not_separate(self):
        records = {
            "a": {"spec": {"method": "kelly"}},
            "b": {"spec": {"rule": "monthly"}},
        }
        with self.assertRaises(ValueError):
            list(joint.separation(["a", "b"], records, ("method", "rule")))

    def test_cross_role_overlap(self):
        def row(gamma):
            return dict(
                event="first",
                unit="first",
                scope="IN",
                status="ERROR",
                spec=dict(method="markowitz", gamma=gamma, rule="monthly"),
                refs=["research/stage_close/s01/README.md"],
                why="Учебный случай",
            )

        packs = {role: [row(1)] for role in joint.feed.ROLES}
        packs["sol_4"] = [row(10)]
        proof = joint.combine(packs)["pairs.csv"].splitlines()
        self.assertEqual(len(proof), 2)
        self.assertIn(",gamma,", proof[1])


if __name__ == "__main__":
    unittest.main()
