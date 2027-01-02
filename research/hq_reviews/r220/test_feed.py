from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r220 import feed as f


class Contract(unittest.TestCase):
    def test_calendar(self):
        strict, flat = f.cases()
        self.assertEqual((strict["months"], flat["months"]), (270, 300))
        self.assertEqual(flat["books"]["B"]["points"][-2]["date"], "2020-12-31")
        self.assertEqual(f.reference()["year"]["end"], "2020-12-30")

    def test_wrong_close(self):
        ref = f.reference()
        ref["year"]["end"] = "2020-12-31"
        with self.assertRaisesRegex(ValueError, "целых акций"):
            f.validate_context(f.cases(), ref)

    def test_scale(self):
        ref = f.reference()
        ref["stress"][0]["delta"] = "3833.103344"
        with self.assertRaisesRegex(ValueError, "сдвига"):
            f.validate_context(f.cases(), ref)

    def test_component(self):
        a, b = f.cases()
        a["pairs"]["B-M"]["components"]["equity_usd"] = "0"
        with self.assertRaisesRegex(ValueError, "сумма"):
            f.validate_path(a)


if __name__ == "__main__":
    unittest.main()
