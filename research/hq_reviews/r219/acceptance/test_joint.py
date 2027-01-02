from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r219.acceptance import joint as j


class Results(unittest.TestCase):
    def setUp(self):
        self.parts = [j.load(k) for k in j.ROLES]

    def test_waiting_vs_ending(self):
        result = j.combine(self.parts)
        x = j.app.select(result, "H-M", 12)
        self.assertEqual([x["books"][k]["below"] for k in ("H", "M")], [198, 198])
        self.assertEqual(x["both"], 195)
        self.assertEqual(
            [
                x["books"]["H"]["entry"][k]
                for k in ("no_return", "fell_again", "end_below")
            ],
            [18, 25, 43],
        )
        y = j.app.select(result, "B-M", 60)
        self.assertEqual(y["books"]["B"]["entry"]["eligible"], 211)
        self.assertEqual(y["relative"]["open"], 1)

    def test_censoring(self):
        self.parts[2]["STRICT"]["books"]["H"]["open_length"] = 1
        with self.assertRaisesRegex(ValueError, "эпизода"):
            j.combine(self.parts)

    def test_off_by_one(self):
        self.parts[2]["STRICT"]["books"]["B"]["longest_recovery"] -= 1
        with self.assertRaisesRegex(ValueError, "вершине"):
            j.combine(self.parts)

    def test_repeated_loss(self):
        self.parts[0]["STRICT"]["books"]["M"]["horizons"]["12"]["fell_again"] += 1
        with self.assertRaisesRegex(ValueError, "снижение"):
            j.combine(self.parts)


if __name__ == "__main__":
    unittest.main()
