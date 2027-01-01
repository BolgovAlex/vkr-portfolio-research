from pathlib import Path
import math, sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r159 import feed as f


def signal(lam, size=0.08):
    return dict(
        c=(size, 0.0),
        e=0.0,
        t=f.RATE,
        y=(size, 0.0),
        z=(0.0, size),
        P=size,
        N=size,
        lambdas={"joint": lam},
    )


class Examples(unittest.TestCase):
    def test_budget(self):
        rows = f.planned([signal(1, 0.02), signal(0, 0.06)])
        self.assertAlmostEqual(rows[0]["lambdas"]["fixed"], 0.25)
        self.assertEqual(rows[0]["past"], 0.5)
        self.assertEqual(rows[1]["past"], 1)
        self.assertAlmostEqual(
            sum(r["turn"]["joint"] - r["turn"]["fixed"] for r in rows), 0.0
        )

    def test_no_future(self):
        one, two = signal(0.35), signal(1)
        x = f.planned([one, two])
        y = f.planned([one, signal(0), two])
        self.assertEqual(x[1]["past"], y[1]["past"])
        self.assertNotEqual(x[0]["lambdas"]["fixed"], y[0]["lambdas"]["fixed"])

    def test_log(self):
        taken = f.planned([signal(0.5)])[0]
        row = f.mark(taken, (0.5, -0.5))
        self.assertAlmostEqual(row["net"]["joint"], math.log((row["a"] + row["b"]) / 2))
        self.assertGreater(
            row["net"]["joint"], (math.log(row["a"]) + math.log(row["b"])) / 2
        )

    def test_missing(self):
        with self.assertRaises(ValueError):
            f.mark(f.planned([signal(1)])[0], (None, 0.1))

    def test_no_budget(self):
        self.assertEqual(f.share(0, 0), 0.5)
        x = f.planned([signal(1, 0)])[0]
        self.assertEqual(x["d"], 0)
        self.assertEqual(len(set(x["turn"].values())), 1)


if __name__ == "__main__":
    unittest.main()
