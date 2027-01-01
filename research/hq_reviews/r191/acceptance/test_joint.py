from fractions import Fraction as F
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Joint(unittest.TestCase):
    def test_atom(self):
        loss = [F(3, 10), F(1, 10), F(-1, 20)]
        d = j.P[0] - j.TAIL
        self.assertEqual(j.tail(loss, j.extreme(d)), (loss[1], loss[0]))
        self.assertEqual(j.tail(loss, j.extreme(d - F(1, 10**18))), (loss[0], loss[0]))

    def test_turn(self):
        for c in ([-3, -1, 1], [-5, -2, 1]):
            d = j.zero(c)
            self.assertEqual(j.dot(c, j.extreme(d)), 0)
            self.assertLess(j.dot(c, j.extreme(d - F(1, 10**12))), 0)
        self.assertEqual(j.zero([-3, -1, 1]), F(1, 12))
        self.assertGreater(j.zero([-5, -2, 1]), j.P[0])

    def test_common_bound(self):
        result = j.assemble()
        for row in result["frontiers"]:
            self.assertLess(F(row["growth_at_es_boundary"]), 0)
            self.assertEqual(row["joint_tv"], row["growth_tv"])
            self.assertEqual(row["attained"], int(row["criterion"] == "full_optimum"))
        # Для B точка между границами риска и входа не допускает положительной доли
        r = [F(z["nav_usd"]) / 100000 - 1 for z in j.feed.books("R19")["B"]]
        q = j.extreme(F(8, 100))
        self.assertLess(j.dot(r, q), 0)
        self.assertLess(j.tail([-x for x in r], q)[1], j.LIMIT)
        self.assertGreater(j.dot(r, j.extreme(F(9, 100))), 0)


if __name__ == "__main__":
    unittest.main()
