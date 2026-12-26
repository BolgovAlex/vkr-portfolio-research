"""Два масштаба сравнения без подбора весов"""

from decimal import Decimal as D
from fractions import Fraction as F

from scores import log_value
from source import FORECASTS


def figure(products, proof):
    navy, gray = "#142e49", "#405773"
    teal, red, blue, plum = "#008579", "#b44114", "#175ca0", "#87315d"
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="760" viewBox="0 0 1440 760">',
           '<title>Вклад активных решений при разной доле прогноза с бустингом</title>',
           '<desc>Слева прирост среднего логарифма. Справа разность приростов около смены лидера</desc>',
           '<rect width="1440" height="760" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, text, size=20, color=navy, weight=400, anchor="start"):
        out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{color}">{text}</text>')

    def line(x1, y1, x2, y2, color, width=1, dash="none"):
        out.append(f'<path d="M{x1:.3f} {y1:.3f}L{x2:.3f} {y2:.3f}" stroke="{color}" '
                   f'stroke-width="{width}" stroke-dasharray="{dash}"/>')

    def root(name):
        r = next(r for r in proof if r["zero"] == "once_"+name)
        u = 50*(F(r["lower"])+F(r["upper"]))
        return D(u.numerator)/u.denominator

    def panel(x0, first, ticks, yticks):
        def x(u):
            return x0+D(560)*(u-first)/(100-first)

        def y(v):
            return 590-D(350)*(v-yticks[0])/(yticks[-1]-yticks[0])

        for t in yticks:
            line(x0, y(t), x0+560, y(t), "#7991a7" if t == 0 else "#d2dee6", 2 if t == 0 else 1)
            label(x0-10, y(t)+6, str(t).replace(".", ","), 18, gray, anchor="end")
        for t in ticks:
            label(x(t), 622, str(t), 18, gray, anchor="middle")

        def curve(key, color, dash="none", width=4):
            h, b = [log_value(products["once", m, key]) for m in FORECASTS]
            line(x(first), y(h+(b-h)*first/100), x(100), y(b), color, width, dash)

        def point(key, color, offset, dy, align):
            u = root(key)
            cx, cy = x(u), y(0)
            out.append(f'<circle cx="{cx:.3f}" cy="{cy:.3f}" r="7" stroke="white" '
                       f'stroke-width="2" fill="{color}"/>')
            label(cx+offset, cy+dy, format(u, ".3f").replace(".", ",")+"%", 19, color, 700, align)
        return curve, point

    label(51, 53, "Как прогноз меняет оценку активных решений", 37, navy, 700)
    label(52, 94, "США   |   Сигнал 31.01.2020   |   Составы на 03.02.2020   |   60 строк в каждой матрице", 22, gray)
    line(52, 118, 1388, 118, "#a9bac8")
    label(52, 158, "Прирост среднего логарифма, б.п.", 25, navy, 700)
    label(763, 158, "Разность приростов при доле от 94%, б.п.", 25, navy, 700)
    for start, key, color, dash in [(53, "B  Келли с бустингом", red, "none"),
                                    (303, "H  Келли с историей", teal, "none"),
                                    (544, "M  Марковиц", navy, "4 5"),
                                    (828, "B минус M", blue, "none"),
                                    (1054, "B минус H", plum, "11 6")]:
        line(start, 198, start+31, 198, color, 4, dash)
        label(start+40, 204, key, 18, color, 600)

    curve, point = panel(102, 0, range(0, 101, 20), range(-10, 21, 5))
    curve("H", teal, width=6)
    curve("M", navy, "4 5", width=3)
    curve("B", red)
    point("B", red, 14, 29, "start")
    curve, point = panel(820, 94, range(94, 101), [D(i)/4 for i in range(-3, 5)])
    curve("B-M", blue)
    curve("B-H", plum, "11 6")
    point("BM", blue, -12, -20, "end")
    point("BH", plum, 14, 30, "start")
    label(720, 664, "Доля сценариев прогноза с бустингом, %", 22, navy, 700, "middle")
    label(52, 703, "Прирост измерен от обязательных выходов до полного пакета. Точки отмечают нулевые значения", 19, gray)
    label(52, 735, "Данные разработки. Показан вариант once. При separate различия границ меньше разрешения рисунка", 19, gray)
    return "\n".join(out+["</g></svg>", ""])
