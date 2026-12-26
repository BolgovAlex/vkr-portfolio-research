"""Иллюстрация к сравнению ставок исторического Келли и Марковица"""

from fractions import Fraction as Q
from html import escape

from account import check
from effects import Curve, DELTA

INK, GRAY, LINE = "#142F40", "#425D70", "#D5E1E7"
BLUE, RUST = "#006893", "#AC3D0C"


def ru(value, digits):
    return f"{float(value):.{digits}f}".replace(".", ",").replace("-", "−")


def chart(books, result):
    common = Curve.from_books(books["H"], books["M"])
    first = Curve.from_books(books["H"], books["M"], True)
    row, = (r for r in result["thresholds"] if r["pair"] == "H-M" and r["period"] == "mean"
            and r["mode"] == "FIRST_ONLY" and r["target"] == "-delta")
    root = (row["fee_lo_bp"] + row["fee_hi_bp"]) / 2
    check(10 < root < 13 < min(books["H"].cap, books["M"].cap), "chart")
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="750" '
           'viewBox="0 0 1280 750" role="img" aria-labelledby="title description">',
           '<title id="title">Как разница тарифов меняет разрыв с Марковицем</title>',
           '<desc id="description">Среднее за январь и февраль 2020 года. При росте ставки '
           'только у исторического Келли нижний порог достигается около '
           + ru(root, 6) + ' б.п. При общем тарифе линия выше порога</desc>',
           '<rect width="1280" height="750" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, s, size=21, color=INK, bold=False, anchor="start"):
        svg.append(f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="{color}" '
                   f'font-size="{size}" font-weight="{700 if bold else 400}">{escape(s)}</text>')

    def line(x, y, a, b, color, weight=1, dash=False):
        pattern = ' stroke-dasharray="10 7"' if dash else ""
        svg.append(f'<path d="M{x:.2f},{y:.2f} L{a:.2f},{b:.2f}" '
                   f'stroke="{color}" stroke-width="{weight}"{pattern}/>')

    def px(fee):
        return 110 + (float(fee) - 10) * 365

    def py(bp):
        return 191 + (-3 - float(bp)) * 154

    label(45, 54, "Как разница тарифов меняет разрыв с Марковицем", 36, bold=True)
    label(46, 96, "Исторический Келли минус календарный Марковиц, средний логарифмический эффект за месяц, б.п.", 21, GRAY)
    y0 = py(-DELTA)
    bottom = py(-5.5)
    svg.append(f'<rect x="110" y="{y0:.2f}" width="1095" height="{bottom-y0:.2f}" fill="#FFF5ED"/>')
    for i in range(6):
        val = -3 - i / 2
        y = py(val)
        line(110, y, 1205, y, LINE)
        label(95, y + 7, ru(val, 1), 20, GRAY, anchor="end")
    for i in range(7):
        b = 10 + i / 2
        line(px(b), bottom, px(b), bottom + 7, GRAY)
        label(px(b), bottom + 33, ru(b, 1), 20, GRAY, anchor="middle")
    line(110, y0, 1205, y0, INK, 2, True)
    label(127, y0 + 34, "Нижний порог −δ = " + ru(-DELTA, 4), 20, INK, True)

    for x, color, name, curve in [(48, BLUE, "Обе ставки меняются вместе", common),
                                  (618, RUST, "У Марковица ставка остается 10 б.п.", first)]:
        line(x, 143, x + 53, 143, color, 5)
        label(x + 66, 150, name, 22, color, True)
        points = []
        for i in range(121):
            fee = 10 + Q(i, 40)
            y = py(curve.values(fee)["mean"])
            check(190 <= y <= bottom, "chart range")
            points.append(f"{px(fee):.2f},{y:.2f}")
        svg.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="5"/>')
        endpoint = curve.values(13)["mean"]
        label(1200, py(endpoint) - (13 if color == BLUE else 34),
              ru(endpoint, 4), 20, color, True, "end")

    x = px(root)
    line(x, y0, x, bottom, RUST, 2, True)
    line(x, y0, x + 70, y0 - 61, RUST, 2)
    svg.append(f'<circle cx="{x:.2f}" cy="{y0:.2f}" r="8" fill="{RUST}" stroke="white" stroke-width="2"/>')
    label(x + 80, y0 - 61, "Ставка " + ru(root, 6) + " б.п.", 24, RUST, True)
    label(x + 80, y0 - 31, "Надбавка " + ru(root - 10, 6) + " б.п.", 20, GRAY)
    label(647, 656, "Ставка исторического Келли, б.п. за сторону", 23, INK, True, "middle")
    line(45, 683, 1235, 683, LINE)
    label(45, 723, "США, 31.12.2019 - 28.02.2020. Сохраненные количества, оба пакета обеспечены в показанном диапазоне", 20, GRAY)
    return "\n".join(svg + ["</g>", "</svg>", ""])
