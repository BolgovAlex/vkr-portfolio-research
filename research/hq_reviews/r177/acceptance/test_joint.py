"""Снимок в новом процессе, отказ, отсутствие сделки и платежи"""

import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, decision, apply


class Account(unittest.TestCase):
    def test_from_saved(self):
        def cli(file, *args):
            return sp.check_output(
                [sys.executable, "-ISB", str(file), *args], text=True
            )

        with tempfile.TemporaryDirectory() as work:
            fn = Path(work) / "account.json"
            cli(
                HERE.parents[1] / "r176/acceptance/app.py",
                "--filled-i",
                "80",
                "--save",
                fn,
            )
            before = fn.read_bytes()
            data = json.loads(
                cli(HERE / "app.py", "--load", fn, "--mode", "half", "--json")
            )
            self.assertEqual(fn.read_bytes(), before)
            result = data["account"]
            self.assertEqual(result["orders"], [80, 80, 33, 33])
            self.assertEqual(result["execution"]["filled"], [40, 80, 33, 33])
            self.assertEqual(result["close"]["state"]["due"], {"sale_M": 3197799000})
            self.assertEqual(result["balance"]["nav"], 100167199000)

    def test_reject(self):
        d = decision(feed.prev.first(80), True, 0, "near")
        before = json.dumps(d)
        full = apply(d, "joint", "full")
        refuse = apply(d, "joint", "reject")
        self.assertEqual(json.dumps(d), before)
        self.assertEqual(full["orders"], refuse["orders"])
        self.assertEqual(refuse["execution"]["filled"], (0, 80, 33, 33))
        self.assertEqual(full["balance"]["fees"] - refuse["balance"]["fees"], 8000000)

    def test_no_buy(self):
        for profile, status in (("opposite", "CONFLICT"), ("quiet", "HOLD")):
            d = decision(feed.prev.first(80), False, 0, profile)
            r = apply(d, "joint", "full")
            self.assertEqual(r["status"], status)
            self.assertEqual(d["rows"]["joint"] is None, status == "CONFLICT")
            self.assertEqual(r["execution"]["rows"], [])
            self.assertEqual(r["payments"]["sales_credit"], 23976 * feed.UNIT)
            self.assertEqual(r["close"]["state"]["due"], {})
            self.assertEqual(r["balance"]["nav"], 100288 * feed.UNIT)

    def test_same_size(self):
        d = decision(feed.prev.first(80), True, 0, "split")
        c, f = d["rows"]["queue"], d["rows"]["fixed"]
        self.assertEqual(f["cost"], c["cost"])
        self.assertTrue(f["passes"])
        self.assertFalse(c["passes"])
        self.assertEqual(d["rows"]["joint"]["count"], 303)


if __name__ == "__main__":
    unittest.main()
