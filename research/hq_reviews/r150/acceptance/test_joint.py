"""Сквозные учебные примеры без брокера и исторических данных"""

import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "results/sol_2"
sys.path.insert(0, str(ROOT.parent))
from r150.feed import prepare
from r150.test_feed import demo
from r150.results.sol_2.api import plan


class Teaching(unittest.TestCase):
    def command(self, name, code, *extra):
        r = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(APP / "manage.py"),
                str(APP / "examples" / (name + ".json")),
                *extra,
            ],
            capture_output=True,
            check=False,
        )
        self.assertEqual(r.returncode, code)
        data = json.loads(r.stdout)
        self.assertEqual(
            data,
            json.loads((APP / "output" / ("example_" + name + ".json")).read_text()),
        )
        return data

    def test_denial(self):
        r = self.command("blocked", 2)
        self.assertEqual(
            (r["status"], r["signed"], r["reasons"]), ("BLOCK", None, ["issuer"])
        )

    def test_repair(self):
        r = self.command("repair", 0, "--repair-buys")
        self.assertEqual((r["status"], r["signed"]), ("ALLOW", [-1, 0, 1, 1]))
        self.assertEqual(r["adjustment"]["first_rejected_scale"], "2/3")

    def test_unconfirmed(self):
        src, marks = demo()
        src.update(e=src["due"] / 10)
        r = prepare(src, marks)
        n = (80, 58)
        self.assertEqual(plan(r, "K", n)["status"], "ALLOW")
        r["exit_confirmed"] = False
        self.assertEqual(plan(r, "K", n)["status"], "UNKNOWN")
        self.assertIsNone(plan(r, "K", n)["signed"])


if __name__ == "__main__":
    unittest.main()
