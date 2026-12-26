from decimal import Decimal
from html import escape


WIDTH = 1392
HEIGHT = 598

SCALES = {
    "B-H": ("Бустинговый Келли - исторический Келли", (0, 500, 1000, 1500, 2000, 2500)),
    "H-M": ("Исторический Келли - Марковиц", (-80, -60, -40, -20, 0)),
    "B-M": ("Бустинговый Келли - Марковиц", (0, 500, 1000, 1500, 2000, 2500)),
}
STAGES = (("Старый", "состав"), ("Обязательные", "выходы"),
          ("Активные", "решения"), ("Полный", "пакет"))
LEVEL = "#294e73"
POSITIVE = "#086c66"
NEGATIVE = "#9a421d"


def text(x, y, value, css, anchor="start", fill=None):
    color = f' fill="{fill}"' if fill else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" class="{css}" text-anchor="{anchor}"{color}>'
            f'{escape(value)}</text>')


def amount(value, signed=False, decimals=2):
    sign = "+" if signed else ""
    return f"{value:{sign},.{decimals}f}".replace(",", " ").replace(".", ",")


def panel(x, row):
    pair = row["pair"]
    title, ticks = SCALES[pair]
    floor, ceiling = ticks[0], ticks[-1]
    left, right = x + 49, x + 416
    top, bottom = 209, 458

    def y(value):
        return bottom - (bottom - top) * (float(value) - floor) / (ceiling - floor)

    old, exits, full = [Decimal(row[f"{kind}_usd"]) for kind in ("old", "exit", "full")]
    exit_change = Decimal(row["exit_change_usd"])
    active_change = Decimal(row["active_change_usd"])
    ends = ((0, old), (old, exits), (exits, full), (0, full))
    values = (old, exit_change, active_change, full)
    centers = [x + 94 + i * 91 for i in range(4)]

    parts = [
        f'<rect x="{x}" y="128" width="428" height="398" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(x + 19, 157, title, "panel-title"),
        text(x + 19, 181, "Отдельная шкала, USD" if pair == "H-M" else "USD", "caption"),
    ]
    for tick in ticks:
        yy = y(tick)
        stroke = "#637688" if tick == 0 else "#e2e8ee"
        width = "1.5" if tick == 0 else "1"
        parts.append(f'<path d="M {left} {yy:.2f} H {right}" stroke="{stroke}" stroke-width="{width}"/>')
        parts.append(text(left - 8, yy + 4, amount(tick, decimals=0), "tick", "end"))
    for i, current in enumerate((old, exits, full)):
        yy = y(current)
        parts.append(f'<path d="M {centers[i] + 25} {yy:.2f} H {centers[i + 1] - 25}" '
                     'stroke="#708496" stroke-width="1.25" stroke-dasharray="3 3"/>')

    for i, (start, stop) in enumerate(ends):
        cx = centers[i]
        value = values[i]
        upper, lower = sorted((y(start), y(stop)))
        color = LEVEL
        if i in (1, 2):
            color = POSITIVE if value >= 0 else NEGATIVE
        height = lower - upper
        parts.append(f'<rect x="{cx - 25}" y="{upper:.2f}" width="50" height="{height:.2f}" '
                     f'fill="{color}"/>')
        label_top = upper - 8
        if i in (0, 3) and value < 0:
            label_top = lower + 17
        parts.append(text(cx, label_top, amount(value, signed=True), "value", "middle", color))
        for j, line in enumerate(STAGES[i]):
            parts.append(text(cx, 486 + 15 * j, line, "stage", "middle"))
    return parts


def render(pairs):
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title description">',
        '<title id="title">Из чего сложился разрыв стоимости к 28.02.2020</title>',
        '<desc id="description">Три каскадные диаграммы разности стоимости портфелей в USD. '
        'Показаны старый состав, изменения от обязательных выходов и активных решений, '
        'полный пакет. Для пары исторического Келли и Марковица дана отдельная шкала.</desc>',
        '<style>'
        'text{font-family:Arial,Helvetica,sans-serif}'
        '.headline{font-weight:700;font-size:30px;fill:#162a3d}'
        '.panel-title{font-weight:700;font-size:17px;fill:#162a3d}'
        '.subtitle{font-size:16px;fill:#364e65}'
        '.caption{font-size:13px;fill:#4c6579}'
        '.stage,.tick{font-size:12px;fill:#364e65}'
        '.value{font-size:15px;font-weight:700}'
        '</style>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f3f6f9"/>',
        text(33, 49, "Из чего сложился разрыв стоимости к 28.02.2020", "headline"),
        text(33, 78, "Разность NAV первой и второй книги, USD. Второй пакет от 03.02.2020",
             "subtitle"),
    ]
    for label, color, x in (("Разность NAV", LEVEL, 34), ("Плюс к разности", POSITIVE, 179),
                            ("Минус к разности", NEGATIVE, 330)):
        parts.extend([f'<rect x="{x}" y="96" width="13" height="13" rx="2" fill="{color}"/>',
                      text(x + 20, 107, label, "caption")])
    for i, row in enumerate(pairs):
        parts.extend(panel(32 + 450 * i, row))
    parts.extend([
        text(33, 556, "На данных разработки США. Комиссии включены в изменения от сделок",
             "caption"),
        text(33, 578, "Старый состав и только обязательные выходы оценены на тех же ценах закрытия",
             "caption"),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"
