"""Проверка общей границы и единиц измерения"""

import unittest, sys
from pathlib import Path
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r214 import feed as f


class Inputs(unittest.TestCase):
    def test_chord(self):
        for c in f.cases():
            z = f.losses(c)
            for x, m in (("0", "H"), ("0.5", "MID"), ("1", "B")):
                self.assertLess(abs(f.chord(z, x) - z[m]), f.TOL)

    def test_primary(self):
        strict = [x for x in f.cases() if x["period"] == "STRICT"]
        self.assertEqual(len(strict), 3)
        worst = min(
            min(z["H"], z["B"]) - max(f.chord(z, x) for x in f.CONTROL)
            for z in map(f.losses, strict)
        )
        self.assertTrue(D("0.7278") < worst < D("0.7279"))
        self.assertTrue(
            all(
                c["active"] == 205
                and c["months"] == 270
                and c["coverage"]["known_rows"] == 3259
                for c in strict
            )
        )

    def test_nonconvex_and_unknown(self):
        with self.assertRaises(ValueError):
            f.chord(dict(H=1, B=1, MID=2), "0.5")
        with self.assertRaises(ValueError):
            f.chord(dict(H=1, B=1, MID=1), "1.0001")
        late = next(c for c in f.cases() if c["id"] == "LATE/EQUAL")
        self.assertEqual(late["rank_unknown"], 5)
        self.assertEqual(late["coverage"]["known_rows"], 475)
        self.assertEqual(
            sum(sum(z.values()) for z in late["counts"]["RANK_GROWTH"].values()), 25
        )


if __name__ == "__main__":
    unittest.main()
