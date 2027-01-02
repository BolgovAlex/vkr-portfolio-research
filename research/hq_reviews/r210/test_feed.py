from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r210 import feed


class Checks(unittest.TestCase):
    def test_preceding(self):
        cases = feed.packets()
        self.assertEqual(len([c for c in cases if c["stress"]["10"]["deficit"]]), 4)
        self.assertTrue(
            all(
                c["stress"]["500"]["remaining"] == c["slack"]
                for c in cases
                if c["signal"] == "2019-12-31"
            )
        )
        self.assertEqual(
            next(c for c in cases if c["id"] == "B/2020-11-30")["stress"]["10"][
                "remaining"
            ],
            -424978762,
        )

    def test_windows(self):
        c = feed.comparison("B-H")
        self.assertEqual(c["delta"], 3833103344)
        self.assertEqual(c["levels"][10]["both"], "False")
        self.assertEqual(c["levels"][10]["sign"], "PASS")

    def test_different_sources(self):
        trades, depth = feed.market()
        self.assertEqual(len({t["case_id"] for t in trades}), 2592)
        self.assertEqual(len({d["id"] for d in depth}), 360)
        self.assertTrue(all(c["start"] == 1000 * feed.USD for c in feed.examples()))


if __name__ == "__main__":
    unittest.main()
