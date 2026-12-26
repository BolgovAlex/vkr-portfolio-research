"""Автономный SVG с границами применимости фиксированных пакетов"""

from fractions import Fraction
from math import ceil, floor, log10
from xml.etree import ElementTree as ET

from .turnover import PAIRS, pair_value


WIDTH, HEIGHT = 1100, 504
TOP, BOTTOM = 142, 364
PLOT_WIDTH = 390
LEFTS = (92, 618)
NAMES = {"H": "Келли с историей", "B": "Келли с бустингом"}


def element(parent, tag, body=None, **fields):
    child = ET.SubElement(parent, tag, {key.replace("_", "-"): str(value) for key, value in fields.items()})
    child.text = body
    return child


def label(parent, x, y, body, size, **attributes):
    return element(parent, "text", body, x=x, y=y, font_size=size, **attributes)


def scales(low, high):
    interval = (high - low) / 4
    order = floor(log10(interval))
    unit = 10 ** order
    step = next(n * unit for n in (1, 2, 5, 10) if n * unit >= interval)
    start, end = floor(low / step), ceil(high / step)
    ticks = [i * step for i in range(start, end + 1)]
    return ticks, max(0, -order)


def build_chart(packages, bounds):
    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": str(WIDTH), "height": str(HEIGHT),
        "viewBox": f"0 0 {WIDTH} {HEIGHT}", "role": "img", "aria-labelledby": "title desc",
        "font-family": "Arial, DejaVu Sans, sans-serif",
    })
    element(root, "title", "Разница оборота с календарным Марковицем", id="title")
    element(root, "desc", "Две возрастающие кривые оборота при ставках 0-50 б.п. Правая зона каждой панели требует другого пакета",
            id="desc")
    element(root, "rect", x=0, y=0, width=WIDTH, height=HEIGHT, fill="#ffffff")
    label(root, 24, 42, "Разница оборота с календарным Марковицем", 30, fill="#162633", font_weight=700)
    label(root, 24, 69, "США, 31.12.2019-28.02.2020  |  два сохраненных пакета  |  разница в процентных пунктах",
          16, fill="#3c5262")
    for left, (model, reference) in zip(LEFTS, PAIRS, strict=True):
        answer = next(row for row in bounds if (row["pair"], row["metric"], row["domain"]) ==
                      (model + "-" + reference, "GAP", "PROTOCOL"))
        rates = packages[model], packages[reference]
        cap = float(answer["funded_upper_fee_bp"])
        low, high = float(answer["min_value"] * 100), float(answer["max_value"] * 100)
        ticks, decimals = scales(low, high)

        def x(fee):
            return round(left + fee / 50 * PLOT_WIDTH, 3)

        def y(value):
            return round(BOTTOM - (value - ticks[0]) / (ticks[-1] - ticks[0]) * (BOTTOM - TOP), 3)

        label(root, left, 114, NAMES[model], 20, fill="#182d3e", font_weight=700)
        element(root, "rect", x=x(cap), y=TOP, width=x(50) - x(cap), height=BOTTOM - TOP, fill="#f3e5e0")
        for value in ticks:
            ypos = y(value)
            element(root, "line", x1=left, x2=x(50), y1=ypos, y2=ypos, stroke="#d4e0e9", stroke_width=1)
            label(root, left - 12, ypos + 5, f"{value:.{decimals}f}".replace(".", ","), 14, text_anchor="end",
                  fill="#3f5565")
        for fee in (0, 10, 20, 30, 40, 50):
            xpos = x(fee)
            label(root, xpos, BOTTOM + 25, str(fee), 14, text_anchor="middle", fill="#3f5565")
        element(root, "line", x1=x(cap), x2=x(cap), y1=TOP, y2=BOTTOM, stroke="#a05035", stroke_width=1.5,
                stroke_dasharray="4 4")
        points = []
        for step in range(101):
            fee = Fraction(step, 2)
            value = float(pair_value(*rates, "GAP", fee) * 100)
            points.append(f"{x(float(fee))},{y(value)}")
        element(root, "polyline", points=" ".join(points), stroke="#23648a", stroke_width=3, fill="none")
        for fee in (3, 10):
            value = float(pair_value(*rates, "GAP", fee) * 100)
            element(root, "circle", cx=x(fee), cy=y(value), r=4, fill="#23648a")
        label(root, left, 416, "Ставка, б.п. за сторону", 14, fill="#405565")
        label(root, left, 440, f"Граница финансирования ≈ {cap:.3f}".replace(".", ",") + " б.п.", 14,
              fill="#a05035", font_weight=600)
    label(root, 24, 476, "Точки на линиях - 3 и 10 б.п.  |  Закрашенная область - PRO_FORMA  |  Шкалы панелей различаются",
          14, fill="#405565")
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
