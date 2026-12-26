"""Границы совместных денежных разностей на двух критических радиусах"""

from html import escape

from values import check

INK, GRAY, LINE = "#102E43", "#3C596B", "#CFDBE1"
BLUE, RUST, GREEN = "#006486", "#AA3F12", "#116C53"


def ru(x, digits=0):
    return f"{float(x):,.{digits}f}".replace(",", " ").replace(".", ",").replace("-", "−")


def chart(data):
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1460" height="890" '
           'viewBox="0 0 1460 890" role="img" aria-labelledby="title description">',
           '<title id="title">Обе версии Келли относительно Марковица</title>',
           '<desc id="description">Достижимые пары разностей в USD при общих ценах. '
           'Слева исторический Келли сравнялся с Марковицем, справа равны все три счета. '
           'Точки на границе реализованы ценами из таблицы joint.csv</desc>',
           '<rect width="1460" height="890" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, string, size=21, color=INK, bold=False, anchor="start"):
        svg.append(f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="{color}" '
                   f'font-size="{size}" font-weight="{700 if bold else 400}">{escape(string)}</text>')

    def line(x, y, a, b, color, weight=1, dash=False):
        pattern = ' stroke-dasharray="9 6"' if dash else ""
        svg.append(f'<path d="M{x:.2f},{y:.2f} L{a:.2f},{b:.2f}" '
                   f'stroke="{color}" stroke-width="{weight}"{pattern}/>')

    def dot(x, y, color, radius=7):
        svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" fill="{color}" '
                   'stroke="white" stroke-width="2.5"/>')

    def panel(goal, left, title, xspan, yspan, xticks, yticks):
        row, = (r for r in data["joint"] if r["goal"] == goal)
        poly = [r for r in data["polygon"] if r["section"] == goal]
        first = goal == "BOTH_GE_M"
        top, bottom, right = 304, 674, left + 564

        def px(x):
            return left + (float(x) - xspan[0]) / (xspan[1] - xspan[0]) * (right - left)

        def py(y):
            return top + (yspan[1] - float(y)) / (yspan[1] - yspan[0]) * (bottom - top)

        label(left - 24, 227, title, 26, INK, True)
        label(left - 24, 265, "Минимальный радиус " + ru(row["r"], 4) + " б.п.", 23, GREEN, True)
        x0, y0 = px(0), py(0)
        width, height, start = (right - left, y0 - top, top) if first else (x0 - left, bottom - y0, y0)
        svg.append(f'<rect x="{left}" y="{start:.2f}" width="{width:.2f}" '
                   f'height="{height:.2f}" fill="#D9F3E6"/>')
        for x in xticks:
            line(px(x), top, px(x), bottom, INK if x == 0 else LINE, 2 if x == 0 else 1)
            label(px(x), bottom + 30, ru(x), 19, GRAY, anchor="middle")
        for y in yticks:
            line(left, py(y), right, py(y), INK if y == 0 else LINE, 2 if y == 0 else 1)
            label(left - 12, py(y) + 7, ru(y), 19, GRAY, anchor="end")

        points = [(px(r["BM_usd"]), py(r["HM_usd"])) for r in poly]
        check(all(left < x < right and top < y < bottom for x, y in points), "plot")
        path = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        svg.append(f'<polygon points="{path}" fill="#288CB1" fill-opacity="0.22" '
                   f'stroke="{BLUE}" stroke-width="3.5"/>')
        initial = data["segments"][0]
        dot(px(initial["origin_x_micro"] / 1e6), py(initial["origin_y_micro"] / 1e6), INK, 8)
        x, y = px(row["BM_usd"]), py(row["HM_usd"])
        if first:
            line(x, y, x + 24, y - 25, RUST, 2)
            label(x + 33, y - 20, "x = " + ru(row["BM_usd"], 2) + ", y = 0", 21, RUST, True)
        else:
            line(left, py(-5*xspan[0]/31), px(-31*yspan[0]/5), bottom, RUST, 2, True)
            line(x, y, x + 26, y - 29, RUST, 2)
            label(x + 33, y - 24, "x = y = 0", 21, RUST, True)
            label(px(2310), py(-330), "5x + 31y = 0", 20, RUST, True)
        dot(x, y, RUST, 9)
        label(left + 282, 743, "Келли с бустингом минус Марковиц, USD", 21, INK, True, "middle")
        label(left + 282, 789, "Раздельно достаточно " + ru(row["max_individual_bp"], 4)
              + " б.п.", 20, GRAY, anchor="middle")

    label(45, 54, "Когда обе версии Келли по одну сторону от Марковица?", 37, INK, True)
    label(46, 99, "По вертикали - исторический Келли минус Марковиц, USD. По горизонтали - бустинг минус Марковиц, USD", 23, GRAY)
    for x, color, caption in [(47, BLUE, "Достижимые пары"), (393, GREEN, "Область условия"),
                              (721, INK, "Выход по отметкам"), (1075, RUST, "Первое касание")]:
        if color in (BLUE, GREEN):
            svg.append(f'<rect x="{x}" y="138" width="26" height="18" stroke="{color}" '
                       f'fill="{color}" fill-opacity="0.20"/>')
        else:
            dot(x + 12, 147, color, 9)
        label(x + 40, 154, caption, 21, color, True)
    line(729, 197, 729, 793, LINE)
    panel("BOTH_GE_M", 100, "Обе не ниже Марковица", (1500, 3500), (-130, 25),
          [1500, 2000, 2500, 3000, 3500], [-120, -90, -60, -30, 0])
    panel("BOTH_LE_M", 827, "Обе не выше Марковица", (-1100, 7700), (-350, 250),
          [0, 2000, 4000, 6000], [-300, -200, -100, 0, 100, 200])
    line(46, 818, 1414, 818, LINE)
    label(46, 860, "США, 28.02.2020. Условная оценка выхода при 10 б.п. за сторону. Шкалы панелей различаются", 21, GRAY)
    return "\n".join(svg + ["</g>", "</svg>", ""])
