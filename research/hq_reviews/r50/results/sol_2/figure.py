"""Детерминированный рисунок R50 для главы ВКР."""

from fractions import Fraction
from xml.etree import ElementTree as ET

from research.hq_reviews.r50.results.sol_2.series import MODELS, PER_USD, SCOPE, decimal_value, drawdown_series


WIDTH, HEIGHT = 1320, 792
X0, X1 = 102, 1198
VALUE_TOP, VALUE_BOTTOM = 158, 403
RISK_TOP, RISK_BOTTOM = 479, 706
COLORS = {"H": "#2459a6", "B": "#08776e", "M": "#ad4d1f", "CASH": "#59677a"}
NAMES = {"H": "Келли с историей", "B": "Келли с бустингом", "M": "Календарный Марковиц", "CASH": "Деньги без дохода"}
DASHES = {"M": "11 4 2 4", "CASH": "9 6"}
INK, MUTED, GRID = "#162437", "#49596d", "#dce3eb"


def _coord(value):
    return format(decimal_value(value), ".2f") if isinstance(value, Fraction) else str(value)


def _node(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {key.replace("_", "-"): _coord(value) for key, value in attrs.items()})


def _label(parent, x, y, value, *, size=15, color=INK, anchor="start", bold=False):
    item = _node(parent, "text", x=x, y=y, fill=color, font_size=size, text_anchor=anchor,
                 font_weight=700 if bold else 400)
    item.text = value
    return item


def _line(parent, x0, y0, x1, y1, color, width=1, **attrs):
    _node(parent, "line", x1=x0, y1=y0, x2=x1, y2=y1, stroke=color, stroke_width=width, **attrs)


def _date(value):
    return f"{value[8:10]}.{value[5:7]}"


def _series(parent, points, model):
    attrs = {"stroke_dasharray": DASHES[model]} if model in DASHES else {}
    _node(parent, "polyline", points=" ".join(f"{_coord(x)},{_coord(y)}" for x, y in points),
          fill="none", stroke=COLORS[model], stroke_width=2.4 if model == "CASH" else 3.2,
          stroke_linecap="round", stroke_linejoin="round", **attrs)


def render(levels):
    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": str(WIDTH), "height": str(HEIGHT),
        "viewBox": f"0 0 {WIDTH} {HEIGHT}", "role": "img", "aria-labelledby": "title desc",
        "font-family": "DejaVu Sans, Arial, sans-serif", "data-scope": SCOPE,
    })
    _node(root, "title", id="title").text = "Стоимость и просадка трех книг США на участке разработки"
    _node(root, "desc", id="desc").text = (
        "Сверху стоимость портфелей и денег, снизу глубина просадки. "
        "Общие даты с 31.12.2019 по 28.02.2020. Максимальные просадки отмечены точками."
    )
    _node(root, "rect", x=0, y=0, width=WIDTH, height=HEIGHT, fill="#ffffff")
    _label(root, 54, 46, "Стоимость и просадка трех политик", size=30, bold=True)
    _label(root, 55, 74, "США, участок разработки с 31.12.2019 по 28.02.2020", size=16, color=MUTED)

    for x, model in zip((55, 333, 612, 930), MODELS):
        dashes = {"stroke_dasharray": DASHES[model]} if model in DASHES else {}
        _line(root, x, 107, x + 32, 107, COLORS[model], 3, **dashes)
        _label(root, x + 42, 112, NAMES[model], size=16)

    dates = [point.date for point in levels["H"]]
    n = len(dates) - 1
    x_positions = [X0 + Fraction((X1 - X0) * i, n) for i in range(n + 1)]
    values = [day.nav for book in levels.values() for day in book]
    tick_value = 2000 * PER_USD
    low = min(values) // tick_value * tick_value
    high = ((max(values) + tick_value - 1) // tick_value) * tick_value
    if high == low:
        high += tick_value
    risk = {model: drawdown_series(levels[model]) for model in MODELS}
    max_risk = max(max(path) for path in risk.values())
    risk_tick = Fraction(2, 100)
    steps = max(1, -(-max_risk // risk_tick))
    risk_top_value = steps * risk_tick

    def value_y(nav):
        return VALUE_TOP + Fraction((high - nav) * (VALUE_BOTTOM - VALUE_TOP), high - low)

    def risk_y(depth):
        return RISK_TOP + depth / risk_top_value * (RISK_BOTTOM - RISK_TOP)

    _label(root, X0, 139, "Стоимость, тыс. USD", size=16, bold=True)
    _label(root, X0, 457, "Глубина просадки, %", size=16, bold=True)
    for tick in range(low, high + 1, tick_value):
        y = value_y(tick)
        _line(root, X0, y, X1, y, GRID)
        _label(root, X0 - 13, y + 5, str(tick // (1000 * PER_USD)), color=MUTED, anchor="end")
    for step in range(steps + 1):
        y = risk_y(risk_tick * step)
        _line(root, X0, y, X1, y, GRID)
        _label(root, X0 - 13, y + 5, str(step * 2), color=MUTED, anchor="end")

    for day, label, side in (
        ("2020-01-02", "02.01 первое исполнение", "start"),
        ("2020-01-31", "31.01 граница частей", "end"),
        ("2020-02-03", "03.02 второе исполнение", "start"),
    ):
        x = x_positions[dates.index(day)]
        for top, bottom in ((VALUE_TOP, VALUE_BOTTOM), (RISK_TOP, RISK_BOTTOM)):
            _line(root, x, top, x, bottom, "#a2afbf", 1.1, stroke_dasharray="4 5")
        label_x = x - 9 if side == "end" else x + 9
        if day == "2020-01-02":
            _label(root, label_x, VALUE_TOP + 20, label, size=13, color=MUTED, anchor=side)
        else:
            _label(root, label_x, VALUE_TOP - 11, label, size=13, color=MUTED, anchor=side)

    for model in ("CASH", "H", "M", "B"):
        _series(root, zip(x_positions, (value_y(day.nav) for day in levels[model])), model)
        _series(root, zip(x_positions, (risk_y(depth) for depth in risk[model])), model)

    maxima = []
    for model in MODELS[:-1]:
        depth = max(risk[model])
        index = risk[model].index(depth)
        maxima.append((risk_y(depth), x_positions[index], model, depth))
    prior_label_y = Fraction(RISK_TOP - 22)
    for y, x, model, depth in sorted(maxima):
        label_y = max(y, prior_label_y + 19)
        prior_label_y = label_y
        _node(root, "circle", cx=x, cy=y, r=4.2, fill=COLORS[model], stroke="#ffffff", stroke_width=1)
        _line(root, x + 6, y, X1 + 12, label_y, COLORS[model])
        text = format(decimal_value(depth * 100), ".2f").replace(".", ",")
        _label(root, X1 + 19, label_y + 5, text, size=14, color=COLORS[model], bold=True)

    for index in (0, 10, 21, 30, 40):
        x = x_positions[index]
        _line(root, x, RISK_BOTTOM, x, RISK_BOTTOM + 6, GRID)
        _label(root, x, RISK_BOTTOM + 26, _date(dates[index]), color=MUTED, anchor="middle")
    _label(root, X0, 765, "Торговые закрытия. Просадка рассчитана от предшествующего максимума на всем окне.",
           size=15, color=MUTED)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n"
