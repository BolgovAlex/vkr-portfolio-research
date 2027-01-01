from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r195 import feed
from r195.acceptance import app, joint


def cli(*args):
    return subprocess.run(
        [sys.executable, "-ISB", HERE.parents[3] / "tools/manage_portfolio.py", *args],
        capture_output=True,
        text=True,
    )


class Joint(unittest.TestCase):
    def test_from_saved_account(self):
        with TemporaryDirectory() as d:
            folder = Path(d) / "test"
            run = cli("demo", folder, "--model", "H", "--sales", "full")
            self.assertEqual(run.returncode, 0, run.stderr)
            book = folder / "first" / "closed" / "next.json"
            original = book.read_bytes()
            args = ("repair", "--book", book)
            result = cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, (HERE / "output/example.txt").read_text())
            report = json.loads(cli(*args, "--json", "--rule", "exit").stdout)
            self.assertEqual(report["full"]["sells"], {"TEST_C": 1, "TEST_F": 2})
            self.assertEqual(report["full"]["cash"], 145956845)
            self.assertEqual(report["alternatives"][-1]["deposit"], 11430000)
            self.assertEqual(original, book.read_bytes())
            self.assertNotEqual(cli(*args, "--bp", "10000").returncode, 0)
            missing = cli("repair", "--book", Path(d) / "absent.json")
            self.assertTrue(missing.returncode and missing.stderr.startswith("UNKNOWN"))
            self.assertNotIn(d, missing.stderr)

    def test_comparison(self):
        data = joint.assemble()
        self.assertEqual((len(data["summary"]), len(data["choices"])), (54, 120))
        self.assertEqual(sum(r["effect"] == "SMALLER" for r in data["summary"]), 48)
        self.assertEqual(
            sum(r["admissible"] for r in data["fills"] if r["confirmation"] == "full"),
            54,
        )
        self.assertFalse(any(r["residual"] for r in data["fills"]))
        for r in data["choices"]:
            if r["deposit"] > 0:
                s = feed.accounts()["/".join(r["key"].split("/")[:2])]
                # Если взнос положителен, запаса выпуска меньше одного цента
                vals = dict(s["old"])
                for cut in r["sells"].split():
                    k, q = cut.split("=")
                    vals[k] -= int(q)
                maximum = max(q * s["marks"][k] * feed.CENT for k, q in vals.items())
                self.assertIn(
                    s["nav"] + r["deposit"] - r["slippage"] - r["fee"] - 10 * maximum,
                    range(feed.CENT),
                )

    def test_limits(self):
        s = dict(
            step=73,
            cash=7000000,
            old={"TEST_A": 1, "TEST_B": 1},
            claims={},
            marks={"TEST_A": 200, "TEST_B": 100},
            active=["TEST_A", "TEST_B"],
            nav=10000000,
        )
        self.assertEqual(feed.once(s, "caps"), {"TEST_A": 1})
        r = app.diagnose(s, "caps", 0)
        self.assertEqual(r["full"]["sells"], s["old"])
        self.assertEqual(r["full"]["nav"], 9999100)
        names = [f"TEST_{i}" for i in range(10)]
        large = dict(
            step=73,
            cash=0,
            old=dict.fromkeys(names, 1),
            claims={},
            marks=dict.fromkeys(names, 100),
            active=names,
            nav=10000000,
        )
        r = app.diagnose(large, "caps", 10)
        self.assertEqual((r["status"], r["frontier_status"]), ("ISSUE_ONLY", "UNKNOWN"))
        self.assertFalse(r["full"]["admissible"])
        self.assertIn("взнос 2,500000", app.render(r))
        single = {**s, "old": {"TEST_A": 1}, "cash": 0, "nav": 2000000}
        fixed = app.diagnose(single, "caps", 10)
        self.assertEqual(
            (fixed["status"], fixed["frontier_status"]), ("PASS", "UNKNOWN")
        )
        self.assertIn("100,000000%", app.render(fixed))
        self.assertIn("взнос 18,000000", app.render(fixed))


if __name__ == "__main__":
    unittest.main()
