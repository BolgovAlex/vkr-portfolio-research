"""Автономная карта денежных вкладов B-M для ВКР"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from math import ceil
from xml.etree import ElementTree as ET

from .inputs import USD


WIDTH = 1100
PANEL_X = (110, 432, 754)
PLOT_WIDTH = 210
PANEL_COLORS = ("#245c86", "#a14c2b", "#216e5b")
STEP = 28
TOP = 164


def usd_label(value):
    with localcontext(prec=50, rounding=ROUND_HALF_EVEN):
        rounded = (Decimal(value.numerator) / Decimal(value.denominator) / USD).quantize(Decimal("0.01"))
    return (format(rounded, "+,.2f") if rounded else "0.00").replace(",", " ").replace(".", ",")


def element(parent, tag, body=None, **fields):
    item = ET.SubElement(parent, tag, {key.replace("_", "-"): str(value) for key, value in fields.items()})
    item.text = body
    return item


def label(parent, x, y, body, size, **attributes):
    return element(parent, "text", body, x=x, y=y, font_size=size, **attributes)


def build_chart(contributions):
    data = {}
    for row in contributions:
        if (row["pair"], row["rounding"]) == ("B-M", "once"):
            ticker = row["symbol"] if row["component"] == "ASSET" else "Комиссия"
            data.setdefault(ticker, {})[row["forecast"]] = row
    entries = []
    for ticker, cards in data.items():
        values = (cards["HIST"]["actual_micro"], cards["HIST"]["tail_micro"], cards["ML"]["tail_micro"])
        if any(values):
            entries.append((ticker, values))
    entries.sort(key=lambda item: (item[0] == "Комиссия", -max(map(abs, item[1])), item[0]))
    maximum = max(abs(value) for _, series in entries for value in series)
    span = max(250, ceil(maximum / (250 * USD)) * 250)
    bottom = TOP + STEP * len(entries)
    height = bottom + 106

    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": str(WIDTH), "height": str(height),
        "viewBox": f"0 0 {WIDTH} {height}", "role": "img", "aria-labelledby": "title desc",
        "font-family": "Arial, DejaVu Sans, sans-serif",
    })
    element(root, "title", "Из чего сложилась денежная разница B-M", id="title")
    element(root, "desc", "Вклады бумаг и комиссии в наблюдаемую разницу и среднее трех худших сценариев HIST и ML",
            id="desc")
    element(root, "rect", x=0, y=0, width=WIDTH, height=height, fill="#ffffff")
    label(root, 24, 42, "Келли с бустингом относительно Марковица", 29, fill="#152533", font_weight=700)
    label(root, 24, 68, "Вклад выпусков и комиссии в разницу B-M, USD", 17, fill="#344b5c")
    label(root, 24, 91, "Удержание США 02.01-03.02.2020  |  PREFIX_R25_R33  |  сценарии once", 14, fill="#4a6374")

    for i, (ticker, _) in enumerate(entries):
        y = TOP + i * STEP
        if i % 2 == 0:
            element(root, "rect", x=24, y=y, width=WIDTH - 48, height=STEP, fill="#f3f6f8")
        label(root, 37, y + 19, ticker, 14, fill="#233b4b", font_weight=600)
    for i, (left, color, title) in enumerate(zip(PANEL_X, PANEL_COLORS,
                                                 ("Факт на 03.02", "Хвост HIST", "Хвост ML"), strict=True)):
        center = left + PLOT_WIDTH // 2
        label(root, left, 124, title, 18, fill=color, font_weight=700)
        for x, tick in ((left, f"-{span}"), (center, "0"), (left + PLOT_WIDTH, f"+{span}")):
            label(root, x, 151, tick, 12, text_anchor="middle", fill="#4a6374")
            element(root, "line", x1=x, x2=x, y1=TOP, y2=bottom, stroke="#8fa3b1" if x == center else "#d2dee6",
                    stroke_width=1)
        for j, (_, series) in enumerate(entries):
            value = series[i]
            length = round(float(abs(value) * (PLOT_WIDTH // 2) / (span * USD)), 2)
            y = TOP + j * STEP
            if length:
                element(root, "rect", x=center - length if value < 0 else center, y=y + 7, width=length,
                        height=13, fill=color, rx=1)
            label(root, left + 298, y + 19, usd_label(value), 14, text_anchor="end", fill="#223442")
        total = sum(series[i] for _, series in entries)
        label(root, left + 298, bottom + 30, usd_label(total), 17, text_anchor="end", fill=color, font_weight=700)
    element(root, "line", x1=24, x2=WIDTH - 24, y1=bottom + 7, y2=bottom + 7, stroke="#a9bac6")
    label(root, 37, bottom + 30, "Итого", 15, fill="#152533", font_weight=700)
    label(root, 24, bottom + 64, "Хвост - среднее трех худших разностей из 60 сценариев каждого прогноза", 13,
          fill="#4a6374")
    label(root, 24, bottom + 84, "Разница первых комиссий выделена строкой. Оценка 03.02 перед вторым пакетом",
          13, fill="#4a6374")
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
