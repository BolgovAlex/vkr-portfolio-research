from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r196 import feed
from r196.acceptance import app


def cli(*args):
    return subprocess.run(
        [sys.executable, "-ISB", *args], capture_output=True, text=True
    )


class Protection(unittest.TestCase):
    def test_owner(self):
        with TemporaryDirectory() as d:
            folder = Path(d) / "test"
            run = cli(
                HERE.parents[3] / "tools/manage_portfolio.py",
                "demo",
                folder,
                "--model",
                "H",
                "--sales",
                "half",
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            book = folder / "first" / "closed" / "next.json"
            original = book.read_bytes()
            args = (HERE / "app.py", "--book", book)
            report = cli(*args)
            self.assertEqual(report.returncode, 0, report.stderr)
            self.assertEqual(report.stdout, (HERE / "output/example.txt").read_text())
            self.assertEqual(
                json.loads(cli(*args, "--json", "--rule", "exit").stdout)["protection"],
                "EXIT_REQUIRED",
            )
            self.assertNotEqual(cli(*args, "--radius-bp", "-1").returncode, 0)
            self.assertEqual(original, book.read_bytes())

    def test_cent_boundary(self):
        s = feed.previous.accounts()["H/half"]
        d = app.diagnose(s, "caps", 100)
        self.assertEqual(d["one_miss"], {"TEST_A": 18350000, "TEST_B": 5030000})
        self.assertEqual(d["turnover"], 109700000)
        self.assertEqual(d["cash"], s["cash"])
        self.assertEqual(d["loss"] + d["new_claim"], 109700000)
        for sold in ({"TEST_A": 1}, {"TEST_B": 1}, d["sells"]):
            self.assertTrue(feed.evaluate(s, "caps", 100, sold, 18350000)["ok"])
        self.assertFalse(feed.evaluate(s, "caps", 100, {"TEST_B": 1}, 18340000)["ok"])
        self.assertFalse(feed.evaluate(s, "exit", 100, {"TEST_A": 1}, 9999990000)["ok"])

    def test_no_sales(self):
        d = app.diagnose(feed.previous.accounts()["M/full"], "caps", 100)
        self.assertEqual(d["protection"], "NO_SALES")
        self.assertIsNone(d["deposit_one_miss"])
        self.assertEqual(d["one_miss"], {})


if __name__ == "__main__":
    unittest.main()
