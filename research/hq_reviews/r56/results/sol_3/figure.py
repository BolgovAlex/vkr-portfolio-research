"""Карта признания и денежная разность вокруг границы при 10 б.п."""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from html import escape

from geometry import Form, polygon_rows


def shown(value, places):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 50
        context.rounding = ROUND_HALF_EVEN
        return format(Decimal(value.numerator)/Decimal(value.denominator), f".{places}f").replace(".", ",")


def write_figure(path, books):
    width, height = 1090, 508
    navy, gray = "#182B44", "#4D5F75"
    grid, left_fill, right_fill = "#D2DCE8", "#DDF0E9", "#E6EDF8"
    green, blue, orange = "#176F62", "#24578B", "#A1492C"
    forms = {m: Form(b.cash, b.proceeds, b.claims) for m, b in books.items()}
    difference = forms["H"].minus(forms["M"])
    root0 = Fraction(-difference.cash, difference.proceeds)
    root1 = Fraction(-difference.cash-difference.claims, difference.proceeds)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Признание при условном выходе, ставка 10 б.п.</title>',
        '<desc id="description">Карта порядка B, H и M по долям выручки и прав на 28 февраля 2020 года. Справа разность H и M с правом FE и без него</desc>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]

    def label(x, y, value, size=14, color=navy, align="start", bold=False):
        weight = 700 if bold else 400
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" fill="{color}" font-weight="{weight}">{escape(value)}</text>')

    def line(x1, y1, x2, y2, color, size=1):
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{size}"/>')

    def shade(points, color):
        coordinate = " ".join(f"{x},{y}" for x, y in points)
        parts.append(f'<polygon points="{coordinate}" fill="{color}"/>')

    label(45, 50, "Признание при условном выходе", 29, bold=True)
    label(45, 79, "США, 28.02.2020. Ставка 10 б.п., конечные позиции двухмесячного участка", 16, gray)
    line(45, 98, 1045, 98, grid)
    top, bottom = 173, 385
    ax, bx, cx, dx = 95, 490, 644, 1030

    label(45, 130, "Порядок трех книг", 20, bold=True)
    label(45, 153, "Вертикаль - доля признанных открытых прав", 14, gray)
    def xleft(x):
        return round(ax + (bx - ax) * x)

    def yleft(y):
        return round(bottom - (bottom - top) * y)

    for row in polygon_rows(forms):
        if row["region_status"] != "STRICT_REGION":
            continue
        coords = [tuple(Fraction(v) for v in point.split(",")) for point in row["vertices"].split()]
        color = left_fill if row["order"] == "B>H>M" else right_fill
        shade(tuple((xleft(x), yleft(y)) for x, y in coords), color)
    for y in (0, 50, 100):
        p = yleft(Fraction(y, 100))
        line(ax, p, bx, p, grid)
        label(ax-12, p+5, f"{y}%", 13, gray, align="end")
    for x in (0, 25, 50, 75, 100):
        p = xleft(Fraction(x, 100))
        line(p, bottom, p, bottom+6, gray)
        label(p, 408, f"{x}%", 13, gray, align="middle")
    line(xleft(root0), bottom, xleft(root1), top, green, 2.7)
    label(xleft(Fraction(17, 100)), 285, "B > H > M", 18, green, align="middle", bold=True)
    label(xleft(Fraction(72, 100)), 285, "B > M > H", 18, blue, align="middle", bold=True)
    label((ax+bx)//2, 433, "Доля признанной выручки", 15, gray, align="middle")

    label(594, 130, "Разность H и M около границы", 20, bold=True)
    label(594, 153, "USD при исключении и при признании права FE", 14, gray)
    lo, hi = Fraction(38, 100), Fraction(46, 100)
    def xright(x):
        return round(cx + (dx - cx) * (x - lo) / (hi - lo))

    def yright(amount):
        return round(bottom - (bottom - top) * (amount + 7) / 14)

    shade(((xright(root0), top), (xright(root1), top), (xright(root1), bottom), (xright(root0), bottom)), left_fill)
    for y in (-7, 0, 7):
        p = yright(y)
        line(cx, p, dx, p, gray if not y else grid, 1.4 if not y else 1)
        label(cx-11, p+5, str(y), 13, gray, align="end")
    for x in (38, 40, 42, 44, 46):
        p = xright(Fraction(x, 100))
        line(p, bottom, p, bottom+6, gray)
        label(p, 408, f"{x}%", 13, gray, align="middle")

    for y, root, color, description in (
        (0, root0, orange, "Без FE"),
        (1, root1, blue, "С правом FE"),
    ):
        vals = [Fraction(difference.value(x, y), 1_000_000) for x in (lo, hi)]
        line(cx, yright(vals[0]), dx, yright(vals[1]), color, 3)
        px, py = xright(root), yright(0)
        parts.append(f'<circle cx="{px}" cy="{py}" r="5" fill="{color}"/>')
        label(px, py-12, shown(root*100, 2)+"%", 14, color, align="middle", bold=True)
        note_x = Fraction(454, 1000)
        note_amount = Fraction(difference.value(note_x, y), 1_000_000)
        label(xright(note_x), yright(note_amount) + 18, description, 15, color, align="end", bold=True)
    label((cx+dx)//2, 433, "Доля признанной выручки", 15, gray, align="middle")
    line(45, 453, 1045, 453, grid)
    label(45, 481, "B - Келли с бустингом, H - Келли с историей, M - календарный Марковиц", 14, gray)
    label(765, 481, "Зеленая полоса - знак зависит от FE", 14, green, bold=True)
    parts.extend(("</g>", "</svg>"))
    path.write_text("\n".join(parts)+"\n", encoding="utf-8")
