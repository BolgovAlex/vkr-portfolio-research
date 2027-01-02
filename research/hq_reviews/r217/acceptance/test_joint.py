"""Проверка календарного охвата и знаков интеграции без частных данных"""

from pathlib import Path
import sys, unittest
from itertools import chain

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r217.acceptance import joint as j


class Results(unittest.TestCase):
    def setUp(self):
        self.parts = [j.load(k) for k in j.ROLES]

    def test_calendar(self):
        for size, slack, width in ((4, 2, 4), (3, 3, 4), (2, 0, 3)):
            c = j.calendar(size, slack, width)
            schedules = list(j.feed.selections(size * width + slack, width))
            self.assertEqual(len(schedules), c["n"])
            self.assertEqual(len(set(chain.from_iterable(schedules))), c["used"])
        self.assertEqual(j.calendar()["excluded"], 105)

    def test_changed_summary(self):
        from unittest.mock import patch

        with patch.object(
            Path,
            "read_bytes",
            return_value=b'{"calendar":{"n":2,"used":300,"windows":259}}',
        ):
            with self.assertRaisesRegex(ValueError, "изменена сводка"):
                j.app.read_summary()

    def test_inversions(self):
        self.parts[0]["pairs"]["B-M"]["strict_inversions"].update(
            on_left=0, on_right=j.feed.N, either=j.feed.N
        )
        with self.assertRaisesRegex(ValueError, "инверсия"):
            j.combine(self.parts)

    def test_commission(self):
        self.parts[3]["pairs"]["B-M"]["strict_flips"] = j.feed.N + 1
        with self.assertRaisesRegex(ValueError, "комиссии"):
            j.combine(self.parts)

    def test_primary(self):
        d = j.combine(self.parts)
        self.assertEqual(d["pairs"]["H-M"]["net"]["negative"], 27)
        self.assertEqual(d["pairs"]["B-M"]["net"]["negative"], j.feed.N)
        self.assertEqual(d["pairs"]["B-M"]["own"]["negative"], 313258)

    def test_risk(self):
        self.parts[0]["hmb_strict"] += 1
        with self.assertRaisesRegex(ValueError, "порядок"):
            j.combine(self.parts)

    def test_growth(self):
        self.parts[3]["pairs"]["H-M"]["net"]["negative"] -= 1
        with self.assertRaisesRegex(ValueError, "рост"):
            j.combine(self.parts)


if __name__ == "__main__":
    unittest.main()
