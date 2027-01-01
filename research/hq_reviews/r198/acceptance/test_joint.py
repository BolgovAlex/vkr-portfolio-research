from pathlib import Path
from tempfile import TemporaryDirectory
import itertools, json, subprocess, sys, unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r198 import feed
from r198.acceptance import app


class Analysis(unittest.TestCase):
    def test_owner(self):
        def run(*cmd):
            return subprocess.run(
                [sys.executable, "-ISB", *cmd], capture_output=True, text=True
            )

        with TemporaryDirectory() as d:
            root = Path(d) / "demo"
            script = HERE / "app.py"
            result = run(
                HERE.parents[3] / "tools/manage_portfolio.py",
                "demo",
                root,
                "--model",
                "B",
                "--sales",
                "full",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            step = root / "first"
            before = {p: p.read_bytes() for p in root.rglob("*.json")}
            reply = run(script, step)
            self.assertEqual(reply.returncode, 0, reply.stderr)
            self.assertEqual(reply.stdout, (HERE / "output/example.txt").read_text())
            report = json.loads(run(script, step, "--json").stdout)
            self.assertEqual(report["bridge"]["net"], -1281456)
            self.assertEqual(report["liquidity"]["stages"]["DONE"]["cash"], 138164508)
            self.assertNotEqual(run(script, root / "second").returncode, 0)
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob("*.json")})

    def test_minimum(self):
        s = dict(feed.cases())["B/full"]
        r = app.analyze(s)
        w = r["witnesses"]
        self.assertEqual([w[k]["count"] for k in ("flip", "caps", "exit")], [2, 3, 7])
        self.assertFalse(w["flip"]["caps"])
        self.assertFalse(w["caps"]["exits"])
        self.assertTrue(w["exit"]["exits"] and w["exit"]["caps"])
        self.assertEqual(w["exit"]["net"], 328142)
        self.assertEqual(
            app.constrained(s, -1281456, r["limits"]["stages"]["DONE"], True, 6)[
                "status"
            ],
            "UNKNOWN",
        )

    def test_tie_and_direction(self):
        s = dict(feed.cases())["B/none"]
        self.assertEqual(app.analyze(s)["witnesses"]["caps"]["status"], "TIE")
        s = dict(feed.cases())["B/full"]
        s = feed.reduced(s, {"TEST_C": 1, "TEST_E": 1, "TEST_G": 1, "TEST_L": 2})
        net = app.bridge(s)["net"]
        self.assertGreater(net, 0)
        q = {name: v["qty"] for name, v in s["buys"].items()}
        best = []
        for values in itertools.product(*(range(v + 1) for v in q.values())):
            t = feed.reduced(s, dict(zip(q, values)))
            if (
                app.bridge(t)["net"] < 0
                and app.checks(app.limits(t)["stages"]["DONE"])["caps"]
            ):
                best.append(sum(q.values()) - sum(values))
        self.assertEqual(app.analyze(s)["witnesses"]["caps"]["count"], min(best))


if __name__ == "__main__":
    unittest.main()
