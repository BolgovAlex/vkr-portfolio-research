"""Два среза совместной доступности на сохраненных счетах."""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from html import escape

from frontier import fixed_segments


def shown(value, places):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 50
        context.rounding = ROUND_HALF_EVEN
        return format(Decimal(value.numerator)/Decimal(value.denominator), f".{places}f").replace(".", ",")


def write_figure(path, jan, feb):
    width, height = 1090, 504
    navy, gray = "#182B44", "#4B5D73"
    grid, pale = "#D2DCE8", "#E6F3EF"
    green, blue, orange = "#176F62", "#24578B", "#A1492C"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Доступность поступлений к двум срезам, США</title>',
        '<desc id="description">31 января показана минимальная доля дивидендов при непрерывном тарифе, 28 февраля показана потребность в ранее поступившей выручке от продаж при ставках 3 и 10 базисных пунктов</desc>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]

    def label(x, y, value, size=14, color=navy, align="start", bold=False):
        weight = 700 if bold else 400
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" fill="{color}" font-weight="{weight}">{escape(value)}</text>')

    def line(x1, y1, x2, y2, color, size=1, dashed=False):
        dash = ' stroke-dasharray="4 4"' if dashed else ""
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{size}"{dash}/>')

    def polygon(points, color, filled=False, size=2.8):
        pts = " ".join(f"{x},{y}" for x, y in points)
        if filled:
            parts.append(f'<polygon points="{pts}" fill="{color}"/>')
        else:
            parts.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{size}" stroke-linejoin="round"/>')

    label(45, 50, "Доступность поступлений к двум срезам", 29, bold=True)
    label(45, 79, "США, 31.01 и 28.02.2020. Фиксированные пакеты, условия одновременно для трех книг", 16, gray)
    line(45, 99, 1045, 99, grid)
    top, bottom = 174, 383
    ax, bx, cx, dx = 95, 490, 644, 1030

    label(45, 130, "31.01. Доля выплат и ставка", 20, bold=True)
    label(45, 153, "Доступная выручка от продаж равна нулю", 14, gray)
    jan_x = lambda b: round(ax+(bx-ax)*(Fraction(b)-40)/6)
    jan_y = lambda share: round(bottom-(bottom-top)*share)
    no_paid = min(case.max_fee(0) for case in jan)
    all_paid = min(case.max_fee(case.paid) for case in jan)
    polygon(((ax, top), (jan_x(all_paid), top), (jan_x(no_paid), bottom), (ax, bottom)), pale, True)
    for y in (0, 50, 100):
        p = jan_y(Fraction(y, 100))
        line(ax, p, bx, p, grid)
        label(ax-12, p+5, f"{y}%", 13, gray, align="end")
    for fee in (40, 42, 44, 46):
        x = jan_x(fee)
        line(x, bottom, x, bottom+6, gray)
        label(x, 406, str(fee), 13, gray, align="middle")
    polygon(((ax, bottom), (jan_x(no_paid), bottom), (jan_x(all_paid), top)), green)
    line(jan_x(all_paid), top, jan_x(all_paid), bottom, gray, dashed=True)
    label(jan_x(all_paid), 166, shown(all_paid, 3), 14, green, align="middle", bold=True)
    label(jan_x(no_paid)+23, 371, shown(no_paid, 3), 14, green, bold=True)
    label((ax+bx)//2, 430, "Ставка, б.п.", 15, gray, align="middle")
    label(45, 468, "Зеленая область - резервы обеспечены", 15, green, bold=True)

    label(594, 130, "28.02. Минимальная доля выручки", 20, bold=True)
    label(594, 153, "Условная потребность третьего пакета", 14, gray)
    feb_x = lambda share: round(cx+(dx-cx)*share)
    feb_y = lambda share: round(bottom-(bottom-top)*(share-Fraction(99, 100))*100)
    for y in (9900, 9925, 9950, 9975, 10000):
        p = feb_y(Fraction(y, 10000))
        line(cx, p, dx, p, grid)
        label(cx-11, p+5, shown(Fraction(y, 100), 2)+"%", 13, gray, align="end")
    for x in (0, 25, 50, 75, 100):
        p = feb_x(Fraction(x, 100))
        line(p, bottom, p, bottom+6, gray)
        label(p, 406, f"{x}%", 13, gray, align="middle")
    for fee, color in ((3, blue), (10, orange)):
        segments = fixed_segments(feb, fee)
        points = [
            (feb_x(segments[0]["payment_share_lo"]), feb_y(segments[0]["sales_share_lo"])),
            *((feb_x(r["payment_share_hi"]), feb_y(r["sales_share_hi"])) for r in segments),
        ]
        polygon(points, color)
        for x, y in points[1:-1]:
            parts.append(f'<circle cx="{x}" cy="{y}" r="5" fill="{color}"/>')
        label(points[-1][0]-8, points[-1][1]-9, f"{fee} б.п.", 15, color, align="end", bold=True)
    label((cx+dx)//2, 430, "Доля доступных выплат", 15, gray, align="middle")
    label(594, 468, "Точка отмечает смену Марковица на Келли с бустингом", 14, gray)
    parts.extend(("</g>", "</svg>"))
    path.write_text("\n".join(parts)+"\n", encoding="utf-8")
