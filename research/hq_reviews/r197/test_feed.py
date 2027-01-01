from fractions import Fraction as Q
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r197 import feed


class Outcomes(unittest.TestCase):
    def test_scale_and_calendar(self):
        groups = feed.outcomes()
        self.assertEqual(groups[1][0].value["H"], Q("127712.41682109053"))
        self.assertEqual(len(set(key for key, *_ in feed.cases())), 36)
        for h, group in groups.items():
            for i, row in enumerate(group):
                self.assertEqual(sum(row.includes(y) for y in feed.YEARS), h)
                for b in feed.BOOKS:
                    terminal = Q(feed.CAPITAL)
                    for year in groups[1][i : i + h]:
                        terminal *= year.value[b] / feed.CAPITAL
                    self.assertEqual(terminal, row.value[b])
        self.assertFalse(groups[10][-1].includes(2008))
        self.assertTrue(groups[10][-1].includes(2018))

    def test_errors(self):
        with feed.FILE.open(encoding="utf-8", newline="") as src:
            rows = list(feed.csv.DictReader(src))
        for bad in (
            rows[:-1],
            rows + [rows[-1]],
            [dict(rows[0], H="0")] + rows[1:],
            [rows[0], rows[0]] + rows[2:],
            [dict(rows[0], end="1997-12-30")] + rows[1:],
        ):
            with self.assertRaises(ValueError):
                feed.decode(bad)


if __name__ == "__main__":
    unittest.main()
