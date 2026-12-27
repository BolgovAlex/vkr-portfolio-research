from fractions import Fraction
from unittest import TestCase
from xml.etree import ElementTree

from chart import price_chart, tick_values


SVG_NS = {"s": "http://www.w3.org/2000/svg"}


def point(cap, low, high, cost_b, cost_m):
    keys = ("cap_bp", "lower_usd", "upper_usd", "cost_b_usd", "cost_m_usd")
    return dict(zip(keys, map(Fraction, (cap, low, high, cost_b, cost_m)), strict=True))


class PriceChartTest(TestCase):
    def setUp(self):
        self.panels = [
            {"year": "2019", "points": [point(0, -1800, -1800, 0, 0), point(300, -8100, 1100, 12, 2912)],
             "first_cap_bp": Fraction(5400, 29), "uniform_max_cap_bp": Fraction(80), "boundary": "upper"},
            {"year": "2020", "points": [point(0, 3100, 3100, 0, 0), point(1200, -39_000, 23_000, 42_500, 400)],
             "first_cap_bp": Fraction(37_200, 421), "uniform_max_cap_bp": Fraction(64), "boundary": "lower"},
            {"year": "2021", "points": [point(0, -2500, -2500, 0, 0), point(780, -11_000, -800, 438, 2138)],
             "first_cap_bp": None, "uniform_max_cap_bp": Fraction(175), "boundary": "upper"},
        ]

    def test_svg_is_deterministic_with_visible_units_and_thresholds(self):
        svg = price_chart(self.panels)
        self.assertEqual(svg, price_chart(list(reversed(self.panels))))
        self.assertTrue(svg.endswith("\n"))
        root = ElementTree.fromstring(svg)
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        texts = " ".join(root.itertext())
        for label in ("31.12.2018-31.12.2021", "Нижняя граница", "Верхняя граница", "б.п. от архивной цены исполнения",
                      "% от старта", "100 000 USD", "Касание 186,2069 б.п.", "Единый сдвиг до 80 б.п.",
                      "Знак сохраняется", "равному конечному капиталу"):
            self.assertIn(label, texts)

    def test_all_series_use_common_scale_and_extend_after_saturation(self):
        root = ElementTree.fromstring(price_chart(self.panels))
        groups = [el for el in root.findall("s:g", SVG_NS) if el.get("data-year") is not None]
        self.assertEqual([group.get("data-year") for group in groups], ["2019", "2020", "2021"])
        for panel, group in zip(self.panels, groups, strict=True):
            series = group.findall("s:polyline", SVG_NS)
            self.assertEqual([el.get("class") for el in series], ["lower", "upper", "cost-b", "cost-m"])
            xs = []
            for el in series:
                coordinates = [value.split(",") for value in el.attrib["points"].split()]
                self.assertEqual(coordinates[-1][1], coordinates[-2][1])
                xs.append(tuple(point[0] for point in coordinates))
            self.assertTrue(all(x == xs[0] for x in xs))
            self.assertAlmostEqual(float(xs[0][-1]) - float(xs[0][0]), 330)
            expected = [] if panel["first_cap_bp"] is None else [str(panel["first_cap_bp"])]
            self.assertEqual([el.attrib["data-first-cap-bp"] for el in group.findall("s:g", SVG_NS)
                              if "data-first-cap-bp" in el.attrib], expected)
            self.assertEqual([el.attrib["data-uniform-max-cap-bp"] for el in group.findall("s:g", SVG_NS)
                              if "data-uniform-max-cap-bp" in el.attrib], [str(panel["uniform_max_cap_bp"])])

    def test_zero_only_panel_still_has_non_degenerate_axes(self):
        panel = {"year": "2020", "points": [point(0, 0, 0, 0, 0)], "first_cap_bp": Fraction(0),
                 "uniform_max_cap_bp": Fraction(0), "boundary": None}
        self.assertEqual(tick_values(Fraction(0), Fraction(0)), [Fraction(0), Fraction(1, 4)])
        svg = price_chart([panel])
        self.assertIn("Равенство на старте", svg)
        self.assertIn('data-first-cap-bp="0"', svg)
