from pathlib import Path
import sys, unittest, json
from hashlib import sha256
from fractions import Fraction

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r219 import feed, prepare


class Order(unittest.TestCase):
    def test_calendar(self):
        days, ready, _, marks = prepare.calendar()
        self.assertEqual((len(days), sum(ready), len(marks)), (271, 205, 96))
        self.assertEqual(feed.MARKS[-2:], (264, 270))

    def test_equal_high_and_rounding(self):
        self.assertEqual(feed.ranks((2, 1, 2, 3, 3)), (1, 0, 1, 2, 2))
        self.assertEqual(prepare.micro("1.0000005"), 1000000)
        self.assertEqual(prepare.micro("1.0000015"), 1000002)
        self.assertEqual(
            feed.ranks((Fraction(5, 3), Fraction(10, 6), Fraction(1, 2))), (1, 1, 0)
        )

    def test_bad_version_and_truncated_path(self):
        s = dict(id="STRICT", months=270, marks=feed.MARKS, ready=[1] * 205 + [0] * 65)
        for key in ("net", "gross", "relative"):
            s[key] = {
                k: [0] * 271 for k in (feed.PAIRS if key == "relative" else feed.BOOKS)
            }
        feed.validate(s)
        raw = json.dumps(s).encode()
        with self.assertRaisesRegex(ValueError, "версия"):
            feed.decode(raw + b" ", sha256(raw).hexdigest())
        s["net"]["H"].pop()
        with self.assertRaisesRegex(ValueError, "уровни"):
            feed.validate(s)


if __name__ == "__main__":
    unittest.main()
