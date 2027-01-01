"""Входные цены, выдача программы и завершение второго этапа"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1] / "results/sol_2/app.py"


class JointTest(unittest.TestCase):
    def run_app(self, content=None, expected=0):
        with tempfile.TemporaryDirectory() as d:
            command = [sys.executable, "-I", "-S", "-B", str(APP), "--json"]
            if content:
                f = Path(d) / "account.json"
                f.write_text(json.dumps(content))
                command.append(str(f))
            p = subprocess.run(command, capture_output=True, text=True, cwd=d)
        self.assertEqual(p.returncode, expected, p.stderr)
        return json.loads(p.stdout)

    def test_two_debits(self):
        r = self.run_app()
        self.assertEqual([x["final"] for x in r["positions"]], [0, 15, 7, 12])
        self.assertEqual(r["second_before_full_credit"], "STOP")
        self.assertEqual(r["second_after_full_credit_at_limit"], "READY")
        self.assertEqual(r["money_usd"]["cash_after_second_at_limit"], "1578.184654")

    def test_missing(self):
        doc = dict(
            currency="USD",
            cash="1000",
            exit_gross="0",
            positions=[dict(id="TEST", quantity=2, price=None, weight="0.05")],
        )
        self.assertEqual(self.run_app(doc, 2)["status"], "STOP")
        doc["positions"][0]["price"] = "10"
        self.assertEqual(self.run_app(doc)["positions"][0]["final"], 5)


if __name__ == "__main__":
    unittest.main()
