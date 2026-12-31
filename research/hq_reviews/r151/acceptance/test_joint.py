"""Точный край лимита и два вымышленных счета"""

from fractions import Fraction as Q
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "results/sol_2"
sys.path.insert(0, str(HERE))
import joint


class TestKnown(unittest.TestCase):
    def command(self, p, code):
        r = subprocess.run(
            [sys.executable, "-I", "-B", str(APP / "manage.py"), str(p)],
            capture_output=True,
        )
        self.assertEqual(r.returncode, code)
        return json.loads(r.stdout)

    def test_limit(self):
        d = Q(1, 10)
        v = Q(10, 109)
        self.assertFalse(joint.impossible((v,), d))
        self.assertTrue(joint.impossible((v, Q(1, 100)), d))
        self.assertFalse(joint.impossible((Q(1, 10),), Q(0)))

    def test_commands(self):
        src = APP / "examples/conditional.json"
        a = self.command(src, 0)
        self.assertEqual(
            (a["status"], a["signed"]), ("CONDITIONAL", [None, 0, 4, None])
        )
        b = self.command(APP / "examples/blocked.json", 2)
        self.assertEqual(
            (b["status"], b["signed"], b["reasons"]), ("BLOCK", None, ["issuer"])
        )
        with tempfile.TemporaryDirectory() as d:
            data = json.loads(src.read_text())
            del data["positions"][0]["frozen_value_usd"]
            p = Path(d) / "unknown.json"
            p.write_text(json.dumps(data))
            c = self.command(p, 3)
            self.assertEqual((c["status"], c["signed"]), ("UNKNOWN", None))


if __name__ == "__main__":
    unittest.main()
