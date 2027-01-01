from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Joint(unittest.TestCase):
    def test_strict(self):
        self.assertTrue(j.joint_gate(dict(high=-1e-9), dict(low=-j.feed.DELTA + 1e-9)))
        self.assertFalse(j.joint_gate(dict(high=0), dict(low=1e-9)))
        self.assertFalse(j.joint_gate(dict(high=-1e-9), dict(low=-j.feed.DELTA)))

    def test_rare(self):
        rows = [{"turn": dict(robust=0, half=1, full=2)}] * 10
        raw = {
            c: {
                b: dict(
                    n=10,
                    mean=0,
                    low=0,
                    high=0,
                    support=((1, 0, 1) if c == "hist" else (10, 8, 9)),
                )
                for b in j.BLOCKS
            }
            for c in j.feed.CONTROLS
        }
        shown = {
            c: {
                b: None if c == "hist" else dict(mean=0, low=0, high=0)
                for b in j.BLOCKS
            }
            for c in j.feed.CONTROLS
        }
        j.check_effects(rows, "turn", raw, shown)
        shown["hist"]["6"] = dict(mean=0, low=0, high=0)
        with self.assertRaises(ValueError):
            j.check_effects(rows, "turn", raw, shown)


if __name__ == "__main__":
    unittest.main()
