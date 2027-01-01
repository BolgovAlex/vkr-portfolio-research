"""Общие входы R203. Одна проверка покрытия и пропусков для пяти работ"""

from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r203 import feed as f


class Cases(unittest.TestCase):
    def test_scope(self):
        cases = list(f.cases())
        rows = [r for c in cases for r in f.lines(c)]
        self.assertEqual(len(cases), 36)
        self.assertEqual(sum(len(c["days"]) for c in cases), 756)
        self.assertEqual(sum(c["phase"] == "MODEL" for c in cases), 15)
        self.assertEqual(
            (
                len(rows),
                sum(bool(r["sent"]) for r in rows),
                sum(bool(r["q"]) for r in rows),
            ),
            (666, 431, 409),
        )
        gaps = [r for r in rows if r["n"] != r["q"]]
        self.assertEqual((len(gaps), sum(r["v"] is None for r in gaps)), (179, 19))

    def test_signal(self):
        before = f.plans()
        for p in before.values():
            self.assertNotIn("fills", p)
            self.assertNotIn("marks", p)
            self.assertNotIn("days", p)
            self.assertEqual(
                sum(
                    r["sent"] * r["limit"] * 10003
                    for r in p["positions"].values()
                    if r["sent"] > 0
                ),
                p["reserve"] * 10000,
            )
            self.assertGreaterEqual(p["slack"], 0)
        self.assertNotIn("marks", f.replies()["B/2020-04-30"])

    def test_missing(self):
        k = "B/2020-04-30"
        p, r, z = f.plans()[k], f.replies()[k], f.endings()[k]
        x = next(
            t for t in f.lines(f.combine(p, r, z)) if t["security"] == "CUSIP.023135106"
        )
        self.assertEqual((x["sent"], x["q"], x["price"]), (-4, 0, None))
        del r["fills"][x["security"]]
        with self.assertRaisesRegex(ValueError, "ответы"):
            f.combine(p, r, z)


if __name__ == "__main__":
    unittest.main()
