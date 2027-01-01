"""Сквозные проверки интерфейса программы из корня проекта"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1] / "results/sol_2/app.py"


def invoke(*args):
    raw = subprocess.check_output(
        [sys.executable, "-I", "-S", "-B", str(APP), *args, "--json"]
    )
    return json.loads(raw)


class Interface(unittest.TestCase):
    def test_partial(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "next.json"
            r = invoke(
                "--case", "rotate", "--variant", "short_sale", "--save", str(path)
            )
            self.assertEqual(r["status"], "WAIT")
            self.assertGreater(sum(r["orders"]["buy"]), 0)
            self.assertEqual(sum(r["fills"]["bought"]), 0)
            self.assertEqual(json.loads(path.read_text()), r["next_book"])
            again = invoke("--load", str(path), "--variant", "full")
            self.assertEqual(again["choice"], r["next_choice"])
            self.assertEqual(again["m"], r["next_m"])

    def test_conflict(self):
        r = invoke("--case", "conflict", "--variant", "full")
        self.assertEqual(r["status"], "CONFLICT")
        self.assertIsNone(r["orders"])
        self.assertIsNone(r["next_book"])


if __name__ == "__main__":
    unittest.main()
