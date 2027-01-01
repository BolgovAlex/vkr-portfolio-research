"""Явное отступление от цели и отсутствие оценки"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1] / "results/sol_2/app.py"


class JointTest(unittest.TestCase):
    def setUp(self):
        self.data = dict(
            currency="USD",
            cash="50",
            exit_gross="400",
            positions=[
                dict(id="TEST_A", quantity=0, price="12.35", weight="0.10"),
                dict(id="TEST_B", quantity=5, price="18.20", weight="0.06"),
            ],
            frozen=[
                dict(
                    id="TEST_LOCK", upper_usd="25", weight="0", basis="Учебная граница"
                )
            ],
        )

    def run_app(self, returncode, *flags):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "input.json"
            f.write_text(json.dumps(self.data))
            p = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(APP), str(f), "--json", *flags],
                capture_output=True,
                text=True,
                cwd=d,
            )
        self.assertEqual(p.returncode, returncode, p.stderr)
        return json.loads(p.stdout)

    def test_explicit_mode(self):
        default = self.run_app(2)
        self.assertEqual(default["mode"], "TARGET")
        self.assertNotIn("orders", default)
        alt = self.run_app(0, "--mode", "LIMIT")
        self.assertTrue(alt["target_departure"])
        self.assertTrue(alt["action"])
        self.assertEqual(alt["second_before_full_credit"], "NO_ORDER")

    def test_partial_cash(self):
        self.data["cash"] = "25"
        alt = self.run_app(0, "--mode", "LIMIT")
        self.assertTrue(alt["target_departure"])
        self.assertEqual(alt["second_before_full_credit"], "STOP")
        self.assertEqual(alt["second_after_full_credit_at_limit"], "READY")

    def test_missing_upper(self):
        del self.data["frozen"][0]["upper_usd"]
        failed = self.run_app(2, "--mode", "LIMIT")
        self.assertEqual(failed["status"], "STOP")
        self.assertNotIn("orders", failed)


if __name__ == "__main__":
    unittest.main()
