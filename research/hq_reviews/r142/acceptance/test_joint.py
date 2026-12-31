import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_middle_window(self):
        x = (0.5, 0, 0.375) + (0.0,) * 17
        y = (0.0, 0.25, 0.125) + (0.0,) * 17
        f = joint.feed
        w = f.integral(x, y)
        r = joint.bridge(dict(x=x, y=y, w=w, wx=f.tail(x)[1], wy=f.tail(y)[1]))
        self.assertAlmostEqual(r["linked"], r["gap"])
        self.assertNotAlmostEqual(r["linked"], r["midpoint"])

    def test_refund_bound_when_tail_changes(self):
        f = joint.feed
        x = (0.2, 0.19) + (0.0,) * 18
        y = (0.1,) * 20
        rows = [dict(gx=0.8, fx=0.02), dict(gx=0.81, fx=0)] + [dict(gx=1.0, fx=0)] * 29
        # Для окон 0 и 1 общий множитель второго месяца уже входит в оба произведения
        rows[0]["gx"] = 0.8 / 0.81
        rows[0]["fx"] = 0.02 / 0.81
        rows[12]["gx"] = 1.0
        case = dict(
            x=x,
            y=y,
            wx=f.tail(x)[1],
            wy=f.tail(y)[1],
            k=[0.0] * 31,
            months=[dict(row, fy=0.0) for row in rows],
        )
        bound = joint.charges(case)["refund_bound"]
        joint.check_refund(case, "x", bound)
        self.assertAlmostEqual(bound, 0.02)
        self.assertLess(max(x) - max((0.18,) + x[1:]), bound)


if __name__ == "__main__":
    unittest.main()
