"""Пользовательская команда в двух процессах и края денежных событий"""

import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import run, feed
from r176.results.sol_2.api import decode, encode


class TestAccount(unittest.TestCase):
    def command(self, *args, ok=True):
        job = sp.run(
            [sys.executable, "-ISB", str(HERE / "app.py"), *args],
            capture_output=True,
            text=True,
        )
        if ok:
            self.assertEqual(job.returncode, 0, job.stderr)
        else:
            self.assertNotEqual(job.returncode, 0)
            self.assertTrue(job.stderr.startswith("STOP"))
            self.assertNotIn("Traceback", job.stderr)
        return job.stdout

    def test_transfer(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "one.json"
            self.command("--filled-i", "80", "--save", f)
            first = f.read_bytes()
            self.assertEqual(decode(first.decode()), feed.first(80))
            row = json.loads(
                self.command(
                    "--load", f, "--credit", "early", "--filled-m", "25", "--json"
                )
            )["strict"]
            self.assertEqual(row, run(feed.first(80), True, 0, reported_m=25))
            self.assertEqual(
                (row["buys"][-1]["decision"]["size"], row["sold"]), (64, 25)
            )
            self.assertEqual(row["third"]["state"]["due"], {"sale_M": 2422575000})
            self.command("--load", f, "--filled-m", "65", ok=False)
            self.command("--save", f, ok=False)
            self.assertEqual(first, f.read_bytes())

    def test_cash_vs_risk(self):
        self.assertIn("подача 64 (ES95)", self.command("--compare"))
        self.assertIn("подача 38 (касса)", self.command("--credit", "late"))
        for early in (True, False):
            case = feed.first(80)
            a = run(case, early, 0, reported_m=0)
            self.assertEqual((a["sold"], a["third"]["state"]["due"]), (0, {}))
            self.assertEqual(a["third"]["state"]["fees"], 56000000)

    def test_dividend(self):
        path = run(feed.first(0), False, 0)
        self.assertEqual(path["second"]["state"]["due"], {"div_I": 0})
        self.assertEqual(path["third"]["state"]["paid"].count("div_I"), 1)
        with self.assertRaises(ValueError):
            feed.post(path["third"]["state"], feed.old.pay("div_I"))

    def test_damage(self):
        s = feed.first(40)
        text = encode(s)
        damaged = json.loads(text)
        damaged["state"]["cash"] += 1
        with self.assertRaises(ValueError):
            decode(json.dumps(damaged))


if __name__ == "__main__":
    unittest.main()
