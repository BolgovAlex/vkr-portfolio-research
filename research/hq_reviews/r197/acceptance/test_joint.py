import subprocess, sys, unittest
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r197 import feed
from r197.acceptance import app


class Comparison(unittest.TestCase):
    def test_exact_ratio(self):
        g = feed.outcomes()[1]
        r = app.analyze(g, "B", "H")
        threshold = r["ratio"]
        self.assertTrue(Q("12.387609") < threshold < Q("12.387610"))
        goal = Q(85000)
        losses, diff, score = app.target(g, "B", "H", 100000, goal, threshold)
        self.assertEqual(score, 0)
        self.assertEqual(diff, r["peak"])
        self.assertEqual(
            [x.end[:4] for x in g if app.deficit_change(x, "B", "H", goal)], ["2008"]
        )
        self.assertEqual([v for v, _ in losses], [1, 1])
        for ratio, sign in ((12, -1), (13, 1)):
            self.assertGreater(
                sign * app.target(g, "B", "H", 50000, goal / 2, Q(ratio))[2], 0
            )
        self.assertEqual(app.limit(Q(-1), Q(0)), ("NEVER", None))
        self.assertEqual(app.limit(Q(0), Q(1)), ("ABOVE", 1))

    def test_horizon(self):
        g = feed.outcomes()[10]
        self.assertEqual(app.analyze(g, "B", "H")["mode"], "NEVER")
        self.assertEqual(app.analyze(g, "H", "B")["extra"], 0)
        with self.assertRaises(ValueError):
            app.target(g, "B", "H", 100000, Q(100000), Q("0.99"))

    def test_discrete_goal(self):
        group = feed.outcomes()[5]
        r = app.analyze(group, "E", "B")
        mode, threshold, z = app.cent_limit(group, r, 1)
        self.assertEqual((mode, z), ("ABOVE", Q("1.07")))
        self.assertTrue(r["ratio"] < Q("1.669") < threshold)
        self.assertEqual(app.decimal(threshold, 6), "1,670448")
        self.assertEqual(app.target(group, "E", "B", 1, z, threshold)[2], 0)

    def test_cli(self):
        r = subprocess.run(
            [
                sys.executable,
                "-ISB",
                HERE / "app.py",
                "--weight",
                "13",
                "--goal",
                "85000",
            ],
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(r.stdout, (HERE / "output/example.txt").read_text())
        self.assertIn("60,14", r.stdout)


if __name__ == "__main__":
    unittest.main()
