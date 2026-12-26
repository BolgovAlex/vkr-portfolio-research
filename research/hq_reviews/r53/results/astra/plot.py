"""Сопоставление прогнозных потерь и денежных результатов на общей строке выпуска"""

from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
from xml.sax.saxutils import escape


def dec(x):
    return D(x.numerator)/x.denominator


def number(x, places):
    return format(x, f"+,.{places}f").replace(",", " ").replace(".", ",")


def figure(sample, deltas):
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 50, ROUND_HALF_EVEN
        return draw(sample, deltas)


navy, gray = "#142f48", "#405b71"
green, blue, burnt = "#006c65", "#135c9a", "#b74716"


def canvas(height, title, description):
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1480" height="{height}" viewBox="0 0 1480 {height}">',
           f'<title>{title}</title>', f'<desc>{description}</desc>',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, text, size=20, color=navy, weight=400, align="start"):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{color}">{escape(text)}</text>')

    def bar(x, y, width, height, fill):
        svg.append(f'<rect x="{x:.3f}" y="{y}" width="{width:.3f}" height="{height}" fill="{fill}"/>')

    return svg, label, bar


def draw(sample, deltas):
    svg, label, bar = canvas(1140, "Ошибка прогноза и результат позиций с 02.01 по 03.02.2020",
                             "Разности потерь ML и HIST по 16 выпускам и денежный результат трех книг")

    def x(v):
        return 458+D("2.54")*v

    label(45, 59, "Где бустинг точнее и сколько принесли позиции", 39, navy, 700)
    label(47, 101, "США   |   Сигнал 31.12.2019   |   Удержание 02.01 - 03.02.2020   |   Данные разработки", 24, gray)
    bar(46, 125, 1388, 1, "#b3c5d1")
    label(291, 166, "Разность потерь ML минус HIST, б.п.", 24, navy, 700)
    label(946, 166, "Результат после комиссии, USD", 24, navy, 700)
    bar(293, 193, 24, 10, blue)
    label(326, 206, "Три квантиля", 19, gray)
    bar(489, 193, 24, 10, burnt)
    label(522, 206, "CRPS", 19, gray)
    label(974, 206, "Келли", 19, navy, 700, "middle")
    label(1161, 206, "Келли", 19, navy, 700, "middle")
    label(1351, 231, "Марковиц", 19, navy, 700, "middle")
    label(974, 231, "с историей", 19, navy, 700, "middle")
    label(1161, 231, "с бустингом", 19, navy, 700, "middle")
    label(46, 251, "Акция", 19, gray, 700)
    label(228, 251, "Итог, %", 19, gray, 700, "end")
    order = sorted(range(len(sample.ids)), key=deltas["quantile"].__getitem__)
    for j in range(len(order)):
        if j % 2 == 0:
            bar(41, 267+46*j, 1394, 46, "#eff5f8")
    for tick in range(-60, 161, 20):
        bar(x(tick), 267, 2 if not tick else 1, 736, "#7190a4" if not tick else "#d7e2e8")
        label(x(tick), 251, str(tick), 17, gray, 400, "middle")
    for j, i in enumerate(order):
        y = 290+46*j
        obs = sample.observed["y"][i]
        label(53, y+7, sample.symbols[i], 21, navy, 700)
        label(219, y+7, number(100*dec(obs), 2), 21, gray, 400, "end")
        for key, offset, color in (("quantile", -12, blue), ("crps_once", 2, burnt)):
            dest = x(10000*dec(deltas[key][i]))
            bar(min(dest, x(0)), y+offset, abs(dest-x(0)), 10, color)
        for right, model in zip((1036, 1223, 1413), ("H", "B", "M"), strict=True):
            book = sample.books[model]
            if book.amounts[i]:
                net = dec(book.amounts[i]*obs-book.fees[i])/1000000
                label(right, y+7, number(net, 2), 21, green if net >= 0 else "#993b24", 600, "end")
            else:
                label(right-36, y+7, "-", 21, gray, 400, "end")
    bar(46, 1012, 1388, 1, "#b3c5d1")
    label(46, 1047, "Слева от нуля точнее бустинг, справа - исторический прогноз. Разность по каждой акции дана до учета ее веса", 21, navy, 600)
    label(46, 1082, "Итог акции включает права за период. Денежный результат учитывает комиссию покупки. Дефис означает отсутствие позиции", 20, gray)
    label(46, 1115, "CRPS рассчитан по 60 сценариям once. При separate различия не видны в масштабе рисунка", 20, gray)
    return "\n".join(svg+["</g></svg>", ""])


def limits(bounds):
    svg, label, bar = canvas(790, "Границы разности потерь при ограничении веса одной акции",
                             "Допустимый диапазон на всем отрезке и увеличение около первых равенств")
    label(45, 59, "Как вес одной акции влияет на сравнение прогнозов", 38, navy, 700)
    label(47, 101, "США   |   02.01 - 03.02.2020   |   Разность средних потерь ML минус HIST, б.п.", 24, gray)
    bar(46, 125, 1388, 1, "#b3c5d1")
    label(47, 170, "Нижняя и верхняя границы", 26, navy, 700)
    label(793, 170, "Где нижняя граница достигает нуля", 26, navy, 700)
    series = [("quantile", "Три квантиля", blue), ("crps_once", "CRPS", burnt)]
    for x0 in (100, 845):
        for j, (_, caption, color) in enumerate(series):
            a = x0+220*j
            bar(a, 202, 32, 5, color)
            label(a+42, 212, caption, 20, color, 600)

    def panel(x0, high, low_y, high_y, ticks, marks, zoom):
        def x(u):
            return x0+dec(565*(u-F(1, 16))/(high-F(1, 16)))

        def y(v):
            return 603-dec(F(355)*(v-low_y)/(high_y-low_y))

        for t in ticks:
            bar(x0, y(t), 565, 2 if not t else 1, "#798e9d" if not t else "#d7e2e8")
            label(x0-12, y(t)+6, str(t), 18, gray, 400, "end")
        for t in marks:
            label(x(F(t)/100), 633, t.replace(".", ","), 19, gray, 400, "middle")
        for metric, _, color in series:
            for side in (("lower",) if zoom else ("lower", "upper")):
                points = []
                for r in bounds["bounds"]:
                    if r["metric"] != metric or r["side"] != side or r["cap_from"] >= high:
                        continue
                    if not points:
                        points.append((r["cap_from"], r["gap_from"]))
                    end = min(high, r["cap_to"])
                    points.append((end, r["intercept"]+r["slope"]*end))
                path = " ".join(f"{x(u):.3f},{y(10000*v):.3f}" for u, v in points)
                svg.append(f'<polyline points="{path}" fill="none" stroke="{color}" '
                           'stroke-width="4" stroke-linejoin="round"/>')
            if zoom:
                u = next(r["first"] for r in bounds["contacts"] if r["metric"] == metric and r["side"] == "lower")
                svg.append(f'<circle cx="{x(u):.3f}" cy="{y(0):.3f}" r="7" stroke="white" '
                           f'stroke-width="2" fill="{color}"/>')
                left = metric == "crps_once"
                label(x(u)+(-13 if left else 13), y(0)+(28 if left else -20),
                      format(100*dec(u), ".4f").replace(".", ",")+"%", 21, color, 700,
                      "end" if left else "start")

    panel(100, F(1), -80, 160, range(-80, 161, 40), ("6.25", "20", "40", "60", "80", "100"), False)
    panel(845, F(9, 100), -35, 25, range(-30, 21, 10), ("6.25", "6.5", "7", "7.5", "8", "8.5", "9"), True)
    label(740, 678, "Максимальный вес одной акции в оценке ошибки, %", 23, navy, 700, "middle")
    label(46, 722, "Ниже нуля точнее бустинг. Выше нуля точнее историческая модель. Ограничение относится к весам оценки 16 акций", 21, navy, 600)
    label(46, 761, "Один интервал разработки. Позиции не менялись. CRPS по матрицам once, различия с separate меньше разрешения графика", 20, gray)
    return "\n".join(svg+["</g></svg>", ""])
