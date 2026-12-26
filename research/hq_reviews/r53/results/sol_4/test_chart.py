import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r53.results.sol_4.chart import write_chart


SVG = {"svg": "http://www.w3.org/2000/svg"}


def _rows(key, series):
    return [
        {key: name, "step_cents": step, "net_micro": value}
        for name, points in series.items()
        for step, value in enumerate(points)
    ]


class ChartTests(unittest.TestCase):
    def test_exact_knots_and_deterministic_layout(self):
        books = _rows("model", {"H": [6, 4, 2, -1, -4], "B": [10, 7, 4, 1, -2], "M": [5, 3, 1, -1, -3]})
        pairs = _rows("pair", {"B-H": [4, 3, 2, 2, 2], "H-M": [1, 1, 1, 0, -1], "B-M": [5, 4, 3, 2, 1]})
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "cost.svg"
            write_chart(path, books, pairs)
            expected = path.read_bytes()
            write_chart(path, reversed(books), reversed(pairs))
            root = ET.fromstring(path.read_bytes())
            self.assertEqual(expected, path.read_bytes())

        lines = root.findall("svg:polyline", SVG)
        self.assertEqual([len(line.attrib["points"].split()) for line in lines], [3, 2, 2, 3, 3, 2])
        self.assertEqual(len(root.findall('svg:line[@class="zero"]', SVG)), 2)
        self.assertIn("02.01-03.02.2020", "".join(root.itertext()))
        self.assertIn("цены, центы на акцию", "".join(root.itertext()))

    def test_single_step_is_visible_in_both_panels(self):
        books = _rows("model", {"H": [3], "B": [2], "M": [1]})
        pairs = _rows("pair", {"B-H": [-1], "H-M": [2], "B-M": [1]})
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "cost.svg"
            write_chart(path, books, pairs)
            self.assertEqual(len(ET.parse(path).findall("svg:circle", SVG)), 6)


if __name__ == "__main__":
    unittest.main()
