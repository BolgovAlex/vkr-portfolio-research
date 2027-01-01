import sys
from pathlib import Path
import tempfile
import unittest
import json
import subprocess
from fractions import Fraction as Q

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, classify, account, example


class Results(unittest.TestCase):
    def test_equivalence(self):
        full, rows = classify(feed.pair("M1"))
        self.assertEqual(full["monthly"]["blocks"]["6"]["verdict"], "EQUIVALENT")
        self.assertTrue(full["limits"]["observed_ok"])
        self.assertEqual(full["limits"]["adaptive_var"], "UNKNOWN")
        self.assertEqual(sum(r["opposite"] for r in rows), 133)

    def test_terminal(self):
        full, _ = classify(feed.pair("M10"))
        c = full["terminal_values"]
        q = Q(*c["cuts"]["c"]["root"])
        self.assertTrue(0 < q < 1)
        self.assertEqual(Q(c["full_usd"]) + (1 - q) * 24 * Q("575.54"), 0)
        self.assertFalse(full["limits"]["observed_ok"])

    def test_modes(self):
        a = account()
        t = a["account"]
        self.assertEqual(tuple(t["orders"]), (80, 80, 33, 33))
        self.assertEqual(tuple(t["execution"]["filled"]), (40, 80, 33, 33))
        self.assertEqual(t["close"]["state"]["due"], {"sale_M": 3197799000})
        r = example()
        self.assertEqual(r["next_positions"]["CUSIP.023135106"], 4)
        self.assertFalse(any("fill" in item for item in r["signal"]["plan"]["rows"]))

    def test_public_cli(self):
        def run(*args):
            return json.loads(
                subprocess.check_output(
                    [sys.executable, "-ISB", str(HERE / "app.py"), *args, "--json"]
                )
            )

        with tempfile.TemporaryDirectory() as work:
            f = Path(work) / "snapshot.json"
            run("account", "--save", str(f))
            before = f.read_bytes()
            r = run("account", "--load", str(f), "--model", "joint", "--mode", "half")
            self.assertEqual(r["account"]["balance"]["nav"], 100167199000)
            self.assertEqual(f.read_bytes(), before)
        self.assertEqual(
            run("archive", "signal", "B", "2020-04-30")["plan"]["submitted"], 12
        )
        self.assertEqual(run("day", "M10", feed.END)["nav_usd"], "-3461.047240")


if __name__ == "__main__":
    unittest.main()
