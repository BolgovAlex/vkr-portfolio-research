"""Подготовить SVG результата при ухудшении цен первого пакета"""

import xml.etree.ElementTree as ET
from fractions import Fraction


_WIDTH = 900
_HEIGHT = 652
_LEFT = 108
_RIGHT = 859
_BOOKS = (
    ("H", "Келли с историей", "#245786", ""),
    ("B", "Келли с бустингом", "#a24a16", "10 5"),
    ("M", "Календарный Марковиц", "#097567", "2 5"),
)
_PAIRS = (
    ("B-H", "B − H", "#a24a16", ""),
    ("H-M", "H − M", "#245786", "10 5"),
    ("B-M", "B − M", "#097567", "2 5"),
)


def _series(rows, key, styles):
    points = {}
    for row in rows:
        identity = row[key], int(row["step_cents"])
        if identity in points:
            raise ValueError(f"Повтор точки SVG {identity}")
        points[identity] = int(row["net_micro"])
    labels = [label for label, *_ in styles]
    if {label for label, _ in points} != set(labels):
        raise ValueError(f"Неполный набор линий SVG {key}")
    maximum = max(step for _, step in points)
    if len(points) != len(labels) * (maximum + 1) or min(step for _, step in points) != 0:
        raise ValueError(f"Неполный диапазон шагов SVG {key}")
    return {label: [points[label, step] for step in range(maximum + 1)] for label in labels}


def _nice_step(span, intervals):
    goal = max(1, (span + intervals - 1) // intervals)
    power = 10 ** (len(str(goal)) - 1)
    return next(power * factor for factor in (1, 2, 5, 10) if power * factor >= goal)


def _x_ticks(maximum):
    step = _nice_step(maximum, 5)
    ticks = list(range(0, maximum + 1, step))
    if ticks[-1] != maximum:
        if len(ticks) > 1 and (maximum - ticks[-1]) * (_RIGHT - _LEFT) < 52 * maximum:
            ticks.pop()
        ticks.append(maximum)
    return ticks


def _y_axis(series):
    low = min(0, *(min(values) for values in series.values()))
    high = max(0, *(max(values) for values in series.values()))
    padding = max(1, (high - low) // 20) if low != high else 1_000_000
    low -= padding
    high += padding
    step = _nice_step(high - low, 6)
    low = (low // step) * step
    high = -(-high // step) * step
    return low, high, range(low, high + 1, step)


def _axis_money(value):
    amount = abs(value)
    whole, micro = divmod(amount, 1_000_000)
    decimal = f",{micro:06d}".rstrip("0") if micro else ""
    sign = "−" if value < 0 else ""
    return sign + f"{whole:,}".replace(",", " ") + decimal


def _knots(values):
    if len(values) <= 2:
        return list(enumerate(values))
    points = [(0, values[0])]
    for index in range(1, len(values) - 1):
        if values[index + 1] - values[index] != values[index] - values[index - 1]:
            points.append((index, values[index]))
    points.append((len(values) - 1, values[-1]))
    return points


def _coordinate(value, low, high, a, b):
    if high == low:
        return str(a)
    offset = round(Fraction(100 * (value - low) * (b - a), high - low))
    whole, hundredths = divmod(100 * a + offset, 100)
    return f"{whole}.{hundredths:02d}"


def _text(root, content, x, y, style, *, anchor="start"):
    node = ET.SubElement(root, "text", x=str(x), y=str(y), attrib={"class": style, "text-anchor": anchor})
    node.text = content


def _line(root, x1, y1, x2, y2, **style):
    ET.SubElement(root, "line", attrib={"x1": str(x1), "y1": str(y1), "x2": str(x2), "y2": str(y2), **style})


def _panel(root, series, styles, title, top, max_step, x_ticks, *, show_ticks):
    bottom = top + 164
    _text(root, title, 36, top - 48, "panel-title")
    for (name, label, color, dash), legend_x in zip(styles, (108, 365, 622), strict=True):
        appearance = {"stroke": color, "stroke-width": "3", "stroke-linecap": "round"}
        if dash:
            appearance["stroke-dasharray"] = dash
        _line(root, legend_x, top - 23, legend_x + 31, top - 23, **appearance)
        _text(root, label, legend_x + 40, top - 17, "legend")

    low, high, y_ticks = _y_axis(series)
    for tick in x_ticks:
        x = _coordinate(tick, 0, max_step, _LEFT, _RIGHT)
        _line(root, x, top, x, bottom, **{"class": "grid"})
        if show_ticks:
            _text(root, str(tick), x, bottom + 22, "tick", anchor="middle")
    for tick in y_ticks:
        y = _coordinate(tick, low, high, bottom, top)
        _line(root, _LEFT, y, _RIGHT, y, **{"class": "zero" if tick == 0 else "grid"})
        ET.SubElement(
            root,
            "text",
            x=str(_LEFT - 12),
            y=y,
            dy="0.35em",
            attrib={"class": "tick", "text-anchor": "end"},
        ).text = _axis_money(tick)

    for name, _, color, dash in styles:
        points = [
            (_coordinate(step, 0, max_step, _LEFT, _RIGHT), _coordinate(net, low, high, bottom, top))
            for step, net in _knots(series[name])
        ]
        if len(points) == 1:
            ET.SubElement(root, "circle", cx=points[0][0], cy=points[0][1], r="3", fill=color)
            continue
        appearance = {
            "points": " ".join(f"{x},{y}" for x, y in points),
            "stroke": color,
            "stroke-width": "2.6",
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
            "fill": "none",
        }
        if dash:
            appearance["stroke-dasharray"] = dash
        ET.SubElement(root, "polyline", attrib=appearance)


def write_chart(path, book_rows, pair_rows):
    """Записать SVG по точкам целочисленных кривых"""
    books = _series(book_rows, "model", _BOOKS)
    pairs = _series(pair_rows, "pair", _PAIRS)
    max_step = len(books["H"]) - 1
    if len(pairs["B-H"]) != max_step + 1:
        raise ValueError("Шкалы уступок двух панелей различаются")
    root = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=str(_WIDTH),
        height=str(_HEIGHT),
        viewBox=f"0 0 {_WIDTH} {_HEIGHT}",
        role="img",
        attrib={"aria-labelledby": "figure-title figure-desc"},
    )
    ET.SubElement(root, "title", id="figure-title").text = "Результат при ухудшении цены покупки"
    ET.SubElement(root, "desc", id="figure-desc").text = (
        "Результаты трех фиксированных портфелей и их попарные разности на интервале 02.01-03.02.2020"
    )
    ET.SubElement(root, "style").text = (
        'text{font-family:Arial,"DejaVu Sans",sans-serif;fill:#16242f}'
        ".title{font-size:30px;font-weight:700}.panel-title{font-size:20px;font-weight:700}"
        ".subtitle,.legend,.axis-title{font-size:16px}.tick{font-size:15px;fill:#354650}"
        ".subtitle{fill:#354650}.grid{stroke:#dbe3e7;stroke-width:1}"
        ".zero{stroke:#637983;stroke-width:1.6}"
    )
    ET.SubElement(root, "rect", x="0", y="0", width=str(_WIDTH), height=str(_HEIGHT), fill="white")
    _text(root, "Результат при ухудшении цены покупки", 36, 44, "title")
    _text(root, "02.01-03.02.2020, фиксированные количества, отсечка по лимитам", 36, 72, "subtitle")
    x_ticks = _x_ticks(max_step)
    _panel(root, books, _BOOKS, "Результат портфеля, USD", 163, max_step, x_ticks, show_ticks=False)
    _panel(root, pairs, _PAIRS, "Попарная разность результатов, USD", 420, max_step, x_ticks, show_ticks=True)
    _text(root, "Дополнительное ухудшение цены, центы на акцию", (_LEFT + _RIGHT) // 2, 637, "axis-title", anchor="middle")
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
