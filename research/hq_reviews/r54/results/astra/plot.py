"""Границы H-M для числа исправлений и начала ленты"""

from decimal import Decimal
from html import escape

from source import METHODS, check

INK, GRAY, LINE = "#132E40", "#415D70", "#D1DFE7"
BLUE, RUST = "#006994", "#B44518"


def money(x):
    return format(Decimal(x) / 1_000_000, "+.2f").replace(".", ",").replace("-", "−")


def chart(data):
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1360" height="760" '
           'viewBox="0 0 1360 760" role="img" aria-labelledby="title description">',
           '<title id="title">Когда Келли с историей может обойти Марковица</title>',
           '<desc id="description">SYNTHETIC_ONLY. Максимум разности в USD при фиксированных '
           'сделках положителен для 3-13 поправок. С пятой публикации в заданной очереди '
           'верхняя граница отрицательна. При пересмотре сделок она всегда отрицательна</desc>',
           '<rect width="1360" height="760" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, s, size=20, color=INK, bold=False, anchor="start"):
        svg.append(f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="{color}" '
                   f'font-size="{size}" font-weight="{700 if bold else 400}">{escape(str(s))}</text>')

    def line(x1, y1, x2, y2, color, width: float = 1, dash=False):
        pattern = ' stroke-dasharray="9 6"' if dash else ""
        svg.append(f'<path d="M{x1:.2f},{y1:.2f} L{x2:.2f},{y2:.2f}" '
                   f'stroke="{color}" stroke-width="{width}"{pattern}/>')

    def point(x, y, color):
        if color == BLUE:
            svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5.5" fill="{color}"/>')
        else:
            svg.append(f'<rect x="{x-5:.2f}" y="{y-5:.2f}" width="10" height="10" fill="{color}"/>')

    label(44, 52, "Когда Келли с историей может обойти Марковица?", 36, bold=True)
    label(45, 93, "Максимум разности их стоимостей в USD. Выше нуля возможно второе место Келли с историей", 22, GRAY)
    for x, color, text in [(46, BLUE, "Сделки зафиксированы (LOCKED)"),
                           (700, RUST, "Сделки пересмотрены (RESTATED)")]:
        line(x, 137, x + 58, 137, color, 4, color == RUST)
        point(x + 29, 137, color)
        label(x + 74, 144, text, 22, color, True)

    def panel(left, right, low, high, grid, ticks, key, xlabel):
        top, bottom = 265, 601
        def px(i):
            return left + (right - left) * i / ticks[-1]
        def py(usd):
            return top + (bottom - top) * (high - usd) / (high - low)
        svg.append(f'<rect x="{left}" y="{top}" width="{right-left}" '
                   f'height="{py(0)-top:.2f}" fill="#E5F4F4"/>')
        for v in grid:
            y = py(v)
            line(left, y, right, y, INK if v == 0 else LINE, 2 if v == 0 else 1)
            label(left - 13, y + 7, str(v).replace("-", "−"), 19, GRAY, anchor="end")
        for t in ticks:
            label(px(t), bottom + 30, t, 19, GRAY, anchor="middle")
        label((left + right) / 2, bottom + 66, xlabel, 21, bold=True, anchor="middle")
        for method, color in zip(METHODS, (BLUE, RUST), strict=True):
            values = [r["max_micro"] for r in data[key] if r["pair"] == "H-M" and r["method"] == method]
            pts = [(px(i), py(v / 1_000_000)) for i, v in enumerate(values[:ticks[-1] + 1])]
            check(all(top <= y <= bottom for x, y in pts), key)
            for (x, y), (a, b) in zip(pts, pts[1:]):
                line(x, y, a, b, color, 3.5, color == RUST)
            for x, y in pts:
                point(x, y, color)
            if color == BLUE and key == "bounds":
                label(px(8), py(0) + 27, money(max(values)) + " при k от 5 до 11",
                      19, BLUE, True, "middle")
            elif color == BLUE:
                for i, dx, dy in [(4, 33, -16), (5, 0, 33)]:
                    x, y = pts[i]
                    label(x + dx, y + dy, money(values[i]), 21, BLUE, True, "middle")

    line(698, 186, 698, 666, LINE)
    label(44, 207, "Любые поправки", 27, bold=True)
    label(44, 238, "Все наборы ровно из k поправок", 21, GRAY)
    panel(109, 655, -350, 50, [0, -100, -200, -300], [0, 3, 5, 8, 11, 13, 16, 19],
          "bounds", "Число поправок k")
    label(742, 207, "Первые публикации по протоколу", 27, bold=True)
    label(742, 238, "Все продолжения после первых t поправок", 21, GRAY)
    panel(805, 1299, -80, 40, [40, 20, 0, -20, -40, -60, -80], list(range(8)),
          "prefix_bounds", "Длина префикса t с 0 до 7")
    line(45, 695, 1315, 695, LINE)
    label(45, 735, "Искусственная сессия S на копии решения 28.02.2020", 20, GRAY)
    label(1314, 735, "SYNTHETIC_ONLY", 18, GRAY, True, "end")
    return "\n".join(svg + ["</g>", "</svg>", ""])
