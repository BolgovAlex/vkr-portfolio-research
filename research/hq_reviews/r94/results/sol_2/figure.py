"""Векторный рисунок годовых сравнений B-M по дневным закрытиям"""

from datetime import date
from math import ceil, floor
from xml.etree.ElementTree import Element, SubElement, indent, tostring

from study import YEARS


WIDTH, HEIGHT = 1500, 870
PALETTE = ("#21618c", "#a44036")
INK = "#263549"
GRID = "#dde4ed"
SUBTLE = "#4b5c72"
BACKGROUND = "#ffffff"
COLORS = dict(B=PALETTE[0], M=PALETTE[1])


def node(parent, tag, body=None, **attributes):
    out = SubElement(parent, tag, {key.replace("_", "-"): str(value) for key, value in attributes.items()})
    out.text = body
    return out


def coord(value):
    return f"{float(value):.2f}"


def line(group, x1, y1, x2, y2, stroke=GRID, width=1, **extra):
    return node(group, "line", x1=coord(x1), y1=coord(y1), x2=coord(x2), y2=coord(y2),
                stroke=stroke, stroke_width=width, **extra)


def label(group, x, y, body, size=17, color=INK, bold=False, align="start"):
    return node(group, "text", body, x=x, y=y, fill=color, font_size=size, text_anchor=align,
                font_weight=700 if bold else 400)


def short(when):
    if when is None:
        return "UNKNOWN"
    return f"{when[8:10]}.{when[5:7]}"


def percent(value, decimals=2):
    return f"{100 * value:.{decimals}f}".replace(".", ",")


def plot_y(value, bottom, height, low, high):
    return bottom - height * (value - low) / (high - low)


def plot_line(group, positions, values, y, stroke):
    points = " ".join(f"{coord(px)},{coord(y(100 * value))}" for px, value in zip(positions, values, strict=True))
    node(group, "polyline", points=points, fill="none", stroke=stroke, stroke_width=2.2,
         stroke_linejoin="round", stroke_linecap="round")


def marker(group, x, y, kind, stroke):
    if kind == "peak":
        node(group, "circle", cx=coord(x), cy=coord(y), r=4.5, fill=BACKGROUND,
             stroke=stroke, stroke_width=2)
    elif kind == "trough":
        coords = ((x, y-5.8), (x+5.8, y), (x, y+5.8), (x-5.8, y))
        points = " ".join(f"{coord(a)},{coord(b)}" for a, b in coords)
        node(group, "polygon", points=points, fill=stroke, stroke=BACKGROUND, stroke_width=1)
    else:
        node(group, "rect", x=coord(x-4.1), y=coord(y-4.1), width=8.2, height=8.2,
             fill=stroke, stroke=BACKGROUND, stroke_width=1)


def lag_for_winner(trace):
    lead = trace.capital_gap[-1]
    if lead == 0:
        return None, None
    side, model = ("LEFT", "B") if lead > 0 else ("RIGHT", "M")
    lag = max((item for item in trace.lags if item.side == side), key=lambda item: item.days, default=None)
    return model, lag


def draw_panel(group, year, trace, start_x, cell_width, cap_low, cap_high, dd_high):
    gap_bottom, depth_bottom, chart_height = 387, 674, 198
    end_x = start_x + cell_width
    center = (start_x + end_x) / 2
    label(group, center, 147, year, size=24, bold=True, align="middle")
    if trace is None:
        label(group, center, 290, "Нет общего окна YEAR", align="middle")
        return
    label(group, center, 174, f"Итог B-M  {percent(trace.capital_gap[-1])} п.п.", size=15, color=SUBTLE, align="middle")
    dates = trace.dates
    min_day, max_day = map(date.fromisoformat, (dates[0], dates[-1]))

    def x(when):
        return start_x + cell_width * (date.fromisoformat(when) - min_day).days / (max_day - min_day).days

    def gap_y(value):
        return plot_y(value, gap_bottom, chart_height, cap_low, cap_high)

    def depth_y(value):
        return plot_y(value, depth_bottom, chart_height, 0, dd_high)

    x_points = [x(when) for when in dates]
    winner, lag = lag_for_winner(trace)
    if lag is not None:
        a, b = x_points[lag.first], x_points[lag.last]
        node(group, "rect", x=coord(a), y=gap_bottom-chart_height, width=coord(max(2, b-a)),
             height=chart_height, fill="#e1e9f1")
    for value in range(cap_low, cap_high + 1, 2):
        py = gap_y(value)
        line(group, start_x, py, end_x, py, "#8d9db3" if value == 0 else GRID,
             1.4 if value == 0 else 1)
        label(group, start_x-8, int(py)+4, str(value), size=13, color=SUBTLE, align="end")
    for value in range(0, dd_high + 1, 3):
        py = depth_y(value)
        line(group, start_x, py, end_x, py)
        label(group, start_x-8, int(py)+4, str(value), size=13, color=SUBTLE, align="end")
    ticks = [(dates[0], "начало"), (f"{year}-04-01", "апр"), (f"{year}-07-01", "июл"),
             (f"{year}-10-01", "окт"), (dates[-1], "конец")]
    for day, name in ticks:
        px = x(day)
        line(group, px, gap_bottom-chart_height, px, gap_bottom)
        line(group, px, depth_bottom-chart_height, px, depth_bottom)
        label(group, px, gap_bottom+20, name, size=13, color=SUBTLE, align="middle")
        label(group, px, depth_bottom+20, name, size=13, color=SUBTLE, align="middle")
    plot_line(group, x_points, trace.capital_gap, gap_y, INK)
    for book, model, phase in ((trace.left, "B", -2.6), (trace.right, "M", 2.6)):
        stroke = COLORS[model]
        plot_line(group, x_points, book.drawdowns, depth_y, stroke)
        worst = book.worst
        if worst is None:
            continue
        labels = []
        for kind, i in (("peak", worst.peak), ("trough", worst.trough), ("recovery", worst.recovery)):
            label_date = dates[i] if i is not None else None
            labels.append(short(label_date))
            if i is not None:
                marker(group, x_points[i]+phase, depth_y(100 * book.drawdowns[i]), kind, stroke)
        text_y = 752 if model == "B" else 775
        label(group, start_x, text_y, f"{model}    " + " / ".join(labels), size=17, color=stroke, bold=True)
    if lag is not None:
        strict = dates[lag.strict_lead] if lag.strict_lead is not None else None
        label(group, start_x, 431, f"Отставание {winner}  {lag.days} закр.", size=15)
        label(group, start_x+184, 431, f"Лидерство снова  {short(strict)}", size=15, color=SUBTLE)


def render(pairs):
    root = Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "width": str(WIDTH), "height": str(HEIGHT),
                           "viewBox": f"0 0 {WIDTH} {HEIGHT}", "role": "img", "aria-labelledby": "title desc"})
    node(root, "title", "Относительный капитал и просадки B и M", id="title")
    node(root, "desc", "Три годовых окна США. Верхний ряд показывает накопленную разность B минус M, "
                        "нижний показывает дневные просадки от собственного пика. Пики, дно и восстановление "
                        "худшей просадки отмечены отдельно для B и M", id="desc")
    node(root, "rect", x=0, y=0, width=WIDTH, height=HEIGHT, fill=BACKGROUND)
    group = node(root, "g", font_family="Arial, Helvetica, sans-serif")
    label(group, 54, 51, "B и M в трех годовых окнах", size=36, bold=True)
    label(group, 54, 78, "США, архивная условная версия. Нормировка на NAV в начале каждого года", size=17,
          color=SUBTLE)
    label(group, 54, 112, "Разность относительных капиталов B минус M, п.п.", size=19, bold=True)
    label(group, 54, 466, "Просадка от собственного пика, %", size=19, bold=True)
    label(group, 54, 725, "Пик / дно / восстановление максимальной годовой просадки, дд.мм", size=17, bold=True)
    line(group, 54, 810, WIDTH-54, 810)
    label(group, 54, 841, "Серый интервал вверху показывает самое длинное отставание итогового лидера пары", size=15,
          color=SUBTLE)
    for x, symbol, word in ((1060, "peak", "пик"), (1140, "trough", "дно"),
                            (1220, "recovery", "восстановление")):
        marker(group, x, 836, symbol, SUBTLE)
        label(group, x+12, 841, word, size=15, color=SUBTLE)
    for i, (model, color) in enumerate(COLORS.items()):
        x = 1190 + 92*i
        line(group, x, 461, x+23, 461, color, 3)
        label(group, x+31, 466, model, size=17, color=color, bold=True)
    annual = {year: pairs.get((year, "YEAR", "B-M")) for year in YEARS}
    gaps = [100 * value for trace in annual.values() if trace is not None for value in trace.capital_gap]
    depths = [100 * book.depth for trace in annual.values() if trace is not None for book in (trace.left, trace.right)]
    cap_low = min(-2, 2 * floor(min(gaps, default=0) / 2))
    cap_high = max(2, 2 * ceil(max(gaps, default=0) / 2))
    dd_high = max(3, 3 * ceil(max(depths, default=0) / 3))
    for index, (year, trace) in enumerate(annual.items()):
        draw_panel(group, year, trace, 85 + 465*index, 413, cap_low, cap_high, dd_high)
    indent(root, space="  ")
    return tostring(root, encoding="unicode") + "\n"
