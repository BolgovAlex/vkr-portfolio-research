from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from r171.results.sol_2 import app


class Check(unittest.TestCase):
    def test_confirm(self):
        plan, paths = app.sample()
        self.assertGreater(app.simple_risk(plan, paths)[1], joint.feed.BUDGET)
        for cancel, final in ((True, "STOP"), (False, "COMPLETE")):
            steps = app.trace(plan, cancel)
            self.assertEqual(steps[-1][1].next_action, final)
            self.assertIn("WAIT_REMAINDER", [state.next_action for _, state in steps])
            self.assertEqual(steps[-1][1].due, 0)

    def test_missing_private_input(self):
        root = Path(__file__).resolve().parents[4]
        cli = joint.HERE.parent / "results/astra/run.py"
        with TemporaryDirectory() as work:
            folder = Path(work)
            out = folder / "out"
            test = subprocess.run(
                [sys.executable, "-IB", cli, root, out, folder / "absent"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(test.returncode, 0)
            self.assertEqual(test.stdout, "")
            self.assertEqual(
                test.stderr.strip(), "STOP - не удалось подтвердить порядок покупок"
            )
            self.assertFalse(out.exists())

    def test_disagree(self):
        parts = {r: joint.saved(r) for r in joint.ROLES}
        parts["sol_4"]["H"]["tickets"] += 1
        with self.assertRaises(ValueError):
            joint.audit(parts, "H")


if __name__ == "__main__":
    unittest.main()
