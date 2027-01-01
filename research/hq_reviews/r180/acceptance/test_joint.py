import sys
from dataclasses import replace
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest
import json
import subprocess
from fractions import Fraction as Q

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, classify, account, example, research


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

    def test_unknown_positions(self):
        real = feed.book
        m = real("M10")
        key = max(m.decisions)
        last = m.decisions[key]
        for pos, why in (
            (None, "TERMINAL_POSITIONS_UNVERIFIED"),
            ({"OTHER": 1}, "OTHER_TERMINAL_POSITIONS"),
        ):
            after = dict(last["after_trade"], positions=pos)
            bad = replace(
                m, decisions={**m.decisions, key: dict(last, after_trade=after)}
            )
            with patch.object(feed, "book", lambda k: bad if k == "M10" else real(k)):
                study, rows = research()
            self.assertEqual(len(rows), 503 * 3)
            self.assertEqual(study["books"]["M10"]["position"]["reason"], why)
            pair = study["pairs"][-1]
            self.assertEqual(pair["isrg"]["kind"], "UNKNOWN")
            self.assertEqual(pair["isrg"]["reason"], why)
            self.assertEqual(pair["terminal_values"]["full_usd"], "-3461.047240")
            self.assertEqual(pair["monthly"]["monthly_bp"], "-12.06420147")
            self.assertEqual(study["pairs"][0]["terminal_values"]["status"], "OK")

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
