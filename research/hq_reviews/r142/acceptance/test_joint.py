import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestJoint(unittest.TestCase):
    def test_single_charge(self):
        # Одна комиссия попадает во множество годовых окон
        f = joint.feed
        rows = [
            dict(a=(), b=(), r=(), m=0.0, gx=1.0, gy=1.0, fx=0.0, fy=0.0)
            for _ in range(270)
        ]
        rows[120].update(fx=0.0003, gx=0.9997)
        x = f.base.annual([r["gx"] for r in rows])
        y = (0.0,) * len(x)
        books = {
            side: dict(
                g=tuple(r["g" + side] for r in rows),
                fee=tuple(r["f" + side] for r in rows),
                loss=loss,
            )
            for side, loss in (("x", x), ("y", y))
        }
        calendar = [
            (d, e, (), {"x": (), "y": ()})
            for d, e in zip(f.DAYS[:-1], f.DAYS[1:], strict=True)
        ]
        case = f.pair(
            "x",
            "y",
            f.verify_windows(books["x"], calendar),
            f.verify_windows(books["y"], calendar),
            calendar,
            books,
        )
        monthly, annual = joint.sources(case)
        self.assertGreaterEqual(joint.support(annual[1]), 5)
        for data in (monthly[2], monthly[4]):
            self.assertEqual(joint.support(data), 1)
            with self.assertRaisesRegex(ValueError, "Недостаточно"):
                joint.protect([data])
        with self.assertRaisesRegex(ValueError, "Недостаточно"):
            joint.summary(case, {"own_pp": 100 * joint.bridge(case)["gap"]})

    def test_neighbor(self):
        with self.assertRaisesRegex(ValueError, "малая сумма"):
            joint.protect([[1.0] * 10, [1.0] * 9 + [2.0]])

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
