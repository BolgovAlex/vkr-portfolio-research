"""Автономный SVG с разворотом парного оборота при оценке выхода"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from math import ceil, floor
from xml.etree import ElementTree as ET

from .inputs import PAIRS


NAMES = {"H": "Келли с историей", "B": "Келли с бустингом", "M": "календарный Марковиц"}
COLORS = ("#245f86", "#a24f31")


def element(parent, tag, body=None, **fields):
    child = ET.SubElement(parent, tag, {key.replace("_", "-"): str(value) for key, value in fields.items()})
    child.text = body
    return child


def label(parent, x, y, body, size, **attributes):
    return element(parent, "text", body, x=x, y=y, font_size=size, **attributes)


def pct_points(value):
    with localcontext(prec=50, rounding=ROUND_HALF_EVEN):
        rounded = (100 * Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal("0.001"))
    return format(rounded, "+.3f").replace(".", ",")


def build_chart(pairs):
    values = {row["pair"]: (row["before"], row["after"]) for row in pairs if row["fee_bp"] == 10}
    domain = [float(100 * number) for row in values.values() for number in row]
    low, high = min(-2, 2 * floor(min(domain) / 2)), max(2, 2 * ceil(max(domain) / 2))
    left, right, top, bottom = 250, 1018, 151, 388

    def x(point):
        return round(left + (point - low) * (right - left) / (high - low), 3)

    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": "1100", "height": "483", "viewBox": "0 0 1100 483",
        "role": "img", "aria-labelledby": "title desc", "font-family": "Arial, DejaVu Sans, sans-serif",
    })
    element(root, "title", "Условный полный выход меняет порядок по обороту", id="title")
    element(root, "desc", "Парные разности нормированного оборота до и с оценкой выхода при тарифе 10 б.п.", id="desc")
    element(root, "rect", x=0, y=0, width=1100, height=483, fill="#ffffff")
    label(root, 24, 42, "Полный выход меняет сравнение оборота", 30, fill="#172533", font_weight=700)
    label(root, 24, 70, "Данные разработки США 31.12.2019-28.02.2020  |  тариф 10 б.п. за сторону", 16, fill="#3b5261")
    for anchor, name, color in zip((24, 233), ("До оценки выхода", "С оценкой выхода"), COLORS, strict=True):
        element(root, "rect", x=anchor, y=101, width=16, height=12, rx=2, fill=color)
        label(root, anchor + 24, 113, name, 15, fill="#253b4a")
    for i in range(low, high + 1, 2):
        xpos = x(i)
        element(root, "line", x1=xpos, x2=xpos, y1=top, y2=bottom, stroke="#8296a3" if i == 0 else "#dae4ea",
                stroke_width=1.5 if i == 0 else 1)
        label(root, xpos, bottom + 21, str(i), 13, text_anchor="middle", fill="#3e5463")
    zero = x(0)
    for i, (first, second) in enumerate(PAIRS):
        middle = top + 36 + i * 75
        label(root, 24, middle - 7, NAMES[first], 15, fill="#223848", font_weight=700)
        label(root, 24, middle + 13, "- " + NAMES[second], 14, fill="#3a5262")
        for offset, raw, color in zip((-13, 10), values[f"{first}-{second}"], COLORS, strict=True):
            point = x(float(100 * raw))
            y = middle + offset
            width = abs(zero - point)
            if width:
                element(root, "rect", x=min(zero, point), y=y - 7, width=round(width, 3), height=14, rx=2, fill=color)
            label(root, point + (8 if raw >= 0 else -8), y + 5, pct_points(raw), 14, fill=color,
                  text_anchor="start" if raw >= 0 else "end")
    label(root, left, bottom + 44, "Разница долей оборота, п.п.", 14, fill="#3e5463")
    label(root, 24, 460, "Оценка выхода по отметкам 28.02. Добавка нормирована на конечный NAV до расходов выхода",
          14, fill="#3e5463")
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
