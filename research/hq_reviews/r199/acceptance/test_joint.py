from pathlib import Path
from tempfile import TemporaryDirectory
import json, sys, subprocess, unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r199.acceptance import app


class Guard(unittest.TestCase):
    def test_owner(self):
        def run(script, *args, ok=True):
            result = subprocess.run(
                [sys.executable, "-ISB", script, *args], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
            return result.stdout if ok else result.stderr

        with TemporaryDirectory() as d:
            manager = HERE.parents[3] / "tools/manage_portfolio.py"
            root = Path(d) / "portfolio"
            doc = Path(d) / "ticket.json"
            script = HERE / "app.py"
            run(manager, "plan", root, "--model", "B")
            run(manager, "sales", root, "--simulate", "full")
            before = {f.name: f.read_bytes() for f in root.iterdir()}
            run(script, root, "--ticket", doc)
            self.assertIn("UNKNOWN", run(script, root, "--reply", doc, ok=False))
            ticket = json.loads(doc.read_bytes())
            self.assertEqual(ticket["orders"]["TEST_C"], [32, 300])
            ticket["reply"]["data"].update(ticket["orders"])

            def write(q):
                ticket["reply"]["data"]["TEST_C"] = [q, 300]
                doc.write_text(json.dumps(ticket))

            write(33)
            self.assertIn("STOP", run(script, root, "--reply", doc, ok=False))
            write(32)
            run(script, root, "--radius-bp", "0", "--reply", doc, ok=False)
            self.assertEqual(before, {f.name: f.read_bytes() for f in root.iterdir()})
            paid = json.loads(run(script, root, "--reply", doc, "--json"))
            self.assertEqual(
                (paid["turnover"], paid["spent"], paid["balance"]),
                (582250000, 582764777, 187235223),
            )
            self.assertEqual(paid["spent"] + paid["balance"], 770000000)
            self.assertEqual(paid["claims"], 139844036)
            self.assertEqual(app.engine.stage(app.engine.resume(root)), "close")
            run(script, root, "--simulate", "full", ok=False)

    def test_stop(self):
        with TemporaryDirectory() as d:
            root = Path(d) / "portfolio"
            manager = HERE.parents[3] / "tools/manage_portfolio.py"
            for cmd in [
                ["plan", root, "--model", "H"],
                ["sales", root, "--simulate", "half"],
            ]:
                subprocess.run(
                    [sys.executable, "-ISB", manager, *cmd],
                    check=True,
                    capture_output=True,
                )
            ticket = Path(d) / "ticket"
            code = subprocess.run(
                [sys.executable, "-ISB", HERE / "app.py", root, "--ticket", ticket],
                capture_output=True,
            ).returncode
            self.assertEqual(code, 1)
            self.assertFalse(ticket.exists() or (root / "buys.json").exists())

    def test_repricing(self):
        for key, s, r in app.feed.cases():
            if key not in ("B/full/100", "B/full/500"):
                continue
            p = app.protect(s, r, key)
            common = p["proportional"]
            diff = {
                name: p["buys"].get(name, 0) - common.get(name, 0)
                for name in p["initial"]
            }
            self.assertEqual(min(diff.values()), 0 if r == 100 else -1)
            if r == 100:
                self.assertEqual(p["turnover"] - p["common_value"], 80200000)
                self.assertFalse(
                    app.feed.evaluate(s, r, dict(p["buys"], TEST_C=33))["ok"]
                )
                self.assertEqual(
                    app.verified_reply(s, p, app.simulated(p, "none"))["free"],
                    s["cash"],
                )


if __name__ == "__main__":
    unittest.main()
