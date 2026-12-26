"""Два масштаба вклада права в результат и ошибку."""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from html import escape
from math import ceil


def number(value, places, signed=False):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 50
        context.rounding = ROUND_HALF_EVEN
        shown = Decimal(value.numerator) / Decimal(value.denominator)
        fmt = f"+.{places}f" if signed and value else f".{places}f"
        return format(shown, fmt).replace(".", ",")


def write_figure(path, events, price_only, full):
    width, height = 1060, 489
    navy, gray = "#172941", "#506177"
    positive, negative, grid = "#146B62", "#9E3F31", "#CED7E2"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Дивидендные права в деньгах и в прогнозной ошибке</title>',
        '<desc id="description">Вклад четырех прав в денежную разность Келли с историей и Марковица и в среднюю разность потерь ML и HIST на 16 бумагах</desc>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]

    def label(x, y, value, size=15, color=navy, anchor="start", strong=False):
        weight = 700 if strong else 400
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{color}" font-weight="{weight}">{escape(value)}</text>')

    def line(x1, y1, x2, y2, color, size=1):
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{size}"/>')

    label(51, 52, "Дивидендные права в деньгах и в прогнозной ошибке", 28, strong=True)
    label(51, 80, "США, 02.01-03.02.2020. Вклад отдельного события при фиксированных позициях", 16, gray)
    line(51, 100, 1009, 100, grid)

    panels = [
        (150, 500, "H − M: вклад в денежную разность", "USD, с учетом количеств акций",
         [row["H_M_effect_micro"] / 1_000_000 for row in events], 2),
        (619, 1009, "ML − HIST: вклад в разность потерь", "б.п., 16 выпусков и три квантиля с равным весом",
         [row["LOSS_ALL_effect_ratio"] * 10_000 for row in events], 4),
    ]
    first_y, step = 188, 50
    for i, event in enumerate(events):
        y = first_y + i * step
        label(51, y+2, event["symbol"], 17, strong=True)
        label(51, y+21, event["ex"][8:]+"."+event["ex"][5:7], 13, gray)
    for left, right, title, unit, data, digits in panels:
        zero = (left + right) // 2
        span = (right - left) // 2 - 33
        limit = Fraction(max(2, ceil(2 * max(map(abs, data))) + 1), 2)
        label(left, 128, title, 19, strong=True)
        label(left, 151, unit, 14, gray)
        for x, tick in ((zero-span, -limit), (zero, 0), (zero+span, limit)):
            if tick:
                line(x, 365, x, 373, grid, 1.4)
            else:
                line(x, 166, x, 373, gray, 1.4)
            label(x, 386, number(tick, 1 if tick else 0), 13, gray, anchor="middle")
        for i, value in enumerate(data):
            y = first_y + i * step
            size = round(Fraction(abs(value), limit) * span)
            color = positive if value > 0 else negative if value < 0 else gray
            if size:
                start = zero - size if value < 0 else zero
                parts.append(f'<rect x="{start}" y="{y-11}" width="{size}" height="22" rx="3" fill="{color}"/>')
            else:
                parts.append(f'<circle cx="{zero}" cy="{y}" r="3" fill="{gray}"/>')
            side = -1 if value < 0 else 1
            label(zero + side*(size+9), y+5, number(value, digits if value else 0, signed=True),
                  15, color, anchor="end" if value < 0 else "start", strong=True)

    line(51, 406, 1009, 406, grid)
    h_m = "H − M от " + number(price_only["H-M"]/1_000_000, 3, True) + " до " + number(full["H-M"]/1_000_000, 3, True) + " USD"
    loss = "ML − HIST от " + number(price_only["LOSS_ALL"]*10_000, 3, True) + " до " + number(full["LOSS_ALL"]*10_000, 3, True) + " б.п."
    label(51, 433, h_m, 16, strong=True)
    label(619, 433, loss, 16, strong=True)
    label(51, 462, "Нижняя строка сравнивает цену без прав с ценой плюс начисленные права", 14, gray)
    parts.extend(("</g>", "</svg>"))
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
