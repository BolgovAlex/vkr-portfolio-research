from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r140 import feed


class TestRelease(unittest.TestCase):
    def test_instant(self):
        t = feed.prepare(feed.previous.candidate((0.09997, 0), 0, (0.1, 0.1), (1, 1)))
        self.assertEqual(t["amounts"], (2,))
        self.assertTrue(feed.permit(t, (2,)))
        self.assertEqual(feed.greedy(t, "strict"), (2,))

    def test_target(self):
        t = feed.prepare(feed.previous.candidate((0.08, 0), 0, (0.02, 0.08), (20, 10)))
        self.assertTrue(feed.permit(t, (0,)))
        self.assertFalse(feed.permit(t, (1,)))
        self.assertTrue(feed.permit(t, (1,), "risk"))
        with self.assertRaises(ValueError):
            feed.permit(t, (True,))

    def test_hold(self):
        t = feed.prepare(feed.previous.candidate((0.04, 0), 0, (0, 0.02), (None, 20)))
        self.assertEqual(t["kind"], "STOP")
        with self.assertRaises(ValueError):
            feed.permit(t, ())


if __name__ == "__main__":
    unittest.main()
