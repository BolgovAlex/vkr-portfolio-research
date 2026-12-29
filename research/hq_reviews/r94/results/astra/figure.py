"""Автономная векторная схема. Координаты получены из весов, без сетки"""

from fractions import Fraction as Q
from xml.sax.saxutils import escape

from simplex import dot


X = (95, 455, 815)
Y = (778, 154, 778)
INK, TEAL, ORANGE = "#132E46", "#115A61", "#874614"
BLACK, DASH = "#133956", "#9C4531"


def xy(weights):
    return float(dot(weights, X)), float(dot(weights, Y))


def point(p):
    x, y = p
    return f"{x:.3f},{y:.3f}"


def loc(num, digits=2):
    return format(Q(num), f".{digits}f").replace(".", ",")


def svg(polygons, segments, weights, axes):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="910" '
             'viewBox="0 0 1400 910" role="img" aria-labelledby="heading desc">',
             '<title id="heading">Лидер по среднему логарифмическому росту при разных весах лет</title>',
             '<desc id="desc">Сверху лидирует B, снизу H. Сплошная линия разделяет '
             'области лидерства. Пунктир показывает ничью B и M ниже H. '
             'При равных весах порядок H, M, B. Без 2019 или 2021 года лидирует B, '
             'без 2020 года лидирует H</desc>',
             '<rect width="1400" height="910" fill="white"/>',
             '<g font-family="Arial, DejaVu Sans, sans-serif">']
    add = parts.append

    def text(x, y, value, size=21, bold=False, align="start", color=INK):
        add(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
            f'font-weight="{700 if bold else 400}" fill="{color}">{escape(value)}</text>')

    def line(p1, p2, color="#708799", width=1.6, dash=""):
        pattern = f' stroke-dasharray="{dash}"' if dash else ""
        add(f'<polyline points="{point(p1)} {point(p2)}" fill="none" stroke="{color}" '
            f'stroke-width="{width}"{pattern}/>')

    def fill(points, color, stroke="none"):
        coords = " ".join(point(p) for p in points)
        add(f'<polygon points="{coords}" fill="{color}" stroke="{stroke}" stroke-width="2.6"/>')

    text(42, 52, "Когда B выходит на первое место", 38, True)
    text(43, 87, "США, 2019-2021. Средний логарифмический рост после учтенных комиссий", 23)
    text(455, 139, "2020", 25, True, "middle")
    triangle = list(zip(X, Y))
    upper = [xy(v) for v in segments["B-H"]]
    lower = [xy(v) for v in segments["B-M"]]
    fill(triangle, "#DDEAF6")
    fill([lower[0], lower[1], upper[1], upper[0]], "#A3DAD2")
    fill([xy(v) for v in polygons["B"]], "#F9E2AA")
    fill(triangle, "none", BLACK)
    line(upper[0], upper[1], BLACK, 4)
    line(lower[0], lower[1], DASH, 3.5, "12 7")
    text(455, 372, "B > H > M", 28, True, "middle", ORANGE)
    text(455, 699, "H > M > B", 29, True, "middle")
    mid = tuple((v+w)/2 for v, w in zip(upper[1], lower[1]))
    line((mid[0]-27, mid[1]+4), (699, mid[1]+4), TEAL, 1.8)
    text(708, round(mid[1]+12), "H > B > M", 23, True, color=TEAL)
    for (x, y), label, col in [(upper[0], "B = H", BLACK), (lower[0], "B = M", DASH)]:
        line((x-56, y), (x, y), col)
        text(round(x-65), round(y+7), label, 21, True, "end", col)

    # В серединных точках сторон по два равных веса. Масштаб не меняем
    for i, label in enumerate(("Без 2019", "Без 2020", "Без 2021")):
        pos = [Q(j != i, 2) for j in range(3)]
        x, y = xy(pos)
        if i != 1:
            side = 1 if not i else -1
            line((x, y), (x+45*side, y-27), BLACK)
            text(round(x+53*side), round(y-21), label, 21, True, "start" if not i else "end")
        else:
            text(455, 815, label, 21, True, "middle")
        add(f'<rect x="{x-2.7}" y="{y-2.7}" width="5.4" height="5.4" fill="white" '
            f'stroke="{INK}" stroke-width="1.7"/>')
    x, y = xy([Q(1, 3)]*3)
    add(f'<circle cx="{x}" cy="{y}" r="8" fill="{INK}" stroke="white" stroke-width="2"/>')
    text(455, 607, "Равные веса", 21, True, "middle")
    for x, label in ((95, "2019"), (815, "2021")):
        text(x, 815, label, 25, True, "middle")

    line((888, 125), (888, 812), "#CFDCE4")
    text(925, 160, "Две границы для 2020 года", 27, True)
    text(925, 197, "2019 и 2021 годы делят остаток поровну", 20)
    crossings = {a["pair"]: Q(a["weight"]) for a in axes if a["focus"] == "2020"}
    for i, (p, label, col, style) in enumerate((
        ("B-M", "B догоняет M, лидирует H", DASH, "11 6"),
        ("B-H", "B делит первое место с H", BLACK, ""),
    )):
        y = 255 + i*92
        line((928, y-10), (989, y-10), col, 3.5, style)
        text(1010, y, loc(100*crossings[p])+"%", 31, True, color=col)
        text(928, y+32, label, 22)
    text(925, 466, "Разность роста, б.п.", 26, True)
    text(1195, 510, "B-M", 21, True, "end")
    text(1345, 510, "B-H", 21, True, "end")
    for i, row in enumerate(weights):
        y = 550 + i*53
        name = "Равные веса" if i == 0 else "Без "+row["case"][-4:]
        line((925, y-28), (1346, y-28), "#CEDAE1", 1.3)
        text(925, y, name, 21)
        for x, field in ((1195, "B-M_bp"), (1345, "B-H_bp")):
            val = Q(row[field])
            text(x, y, ("+" if val > 0 else "")+loc(val), 22, True, "end", TEAL if val > 0 else INK)
    text(925, 770, "H опережает M при любых весах", 23, True)
    text(925, 801, "M нигде не занимает первое место", 21)
    line((43, 842), (1350, 842), "#C1D1D8")
    text(43, 878, "В вершине весь вес у одного года. На середине стороны два года имеют равные веса. "
         "Это проверка чувствительности на данных разработки", 18)
    add("</g></svg>")
    return "\n".join(parts)+"\n"
