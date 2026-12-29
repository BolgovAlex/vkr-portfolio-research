"""Автономные интервалы в логарифмических б.п. за месяц"""

from fractions import Fraction as Q
from xml.sax.saxutils import escape

from circular import DELTA
from inputs import YEARS


INK, BLUE, ORANGE = "#152E43", "#006A87", "#B65120"
BAND, EDGE = "#D2EBDF", "#287052"
LEFT, RIGHT = 185, 970


def label(value):
    return format(Q(value), ".2f").replace(".", ",")


def plot(panel):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1570" height="1030" '
             'viewBox="0 0 1570 1030" role="img" aria-labelledby="heading desc">',
             '<title id="heading">Парные разности роста по полным календарным месяцам</title>',
             '<desc id="desc">Сравнение трех пар за каждый год. У всех девяти '
             'интервалы пересекают ноль. У H-M оценки внутри порогов, но их верхние '
             'границы выходят выше порога. Нижняя шкала увеличена.</desc>',
             '<rect width="1570" height="1030" fill="#ffffff"/>',
             '<g font-family="Arial, DejaVu Sans, sans-serif">']
    add = parts.append

    def text(x, y, value, size=21, bold=False, align="start", color=INK):
        add(f'<text x="{x:.2f}" y="{y}" text-anchor="{align}" font-size="{size}" '
            f'font-weight="{700 if bold else 400}" fill="{color}">{escape(value)}</text>')

    def line(x, y, u, v, color=INK, width=1.5, pattern=""):
        dash = f' stroke-dasharray="{pattern}"' if pattern else ""
        add(f'<line x1="{x:.3f}" y1="{y}" x2="{u:.3f}" y2="{v}" '
            f'stroke="{color}" stroke-width="{width}"{dash}/>')

    def dot(x, y):
        add(f'<circle cx="{x:.3f}" cy="{y}" r="7" stroke="white" stroke-width="1.8" fill="{INK}"/>')

    text(38, 53, "Интервалы разности роста включают ноль во всех девяти сравнениях", 34, True)
    text(40, 93, "США, отдельные годовые старты. Левая книга минус правая, логарифмические б.п. за месяц", 24)
    dot(50, 141)
    text(67, 148, "Исходное среднее", 21)
    line(289, 141, 339, 141, BLUE, 6)
    text(352, 148, "10 000 пересборок", 21)
    line(582, 141, 632, 141, ORANGE, 4)
    text(645, 148, "Все 144 набора", 21)
    add(f'<rect x="866" y="129" width="38" height="22" fill="{BAND}" stroke="{EDGE}"/>')
    text(920, 148, f"От −δ до +δ, где δ = {label(DELTA)} б.п. в месяц", 21)
    line(38, 178, 1532, 178, "#BFCED7")
    table = {(r["pair"],r["year"]): r for r in panel}

    def scale(pairs, limits, ticks, top, caption):
        lo, hi = limits
        height = len(pairs)*3*60
        bottom = top + height

        def pos(bp):
            return LEFT + (float(bp)-lo)*(RIGHT-LEFT)/(hi-lo)

        text(40, top-23, caption, 23, True)
        text(1088, top-23, "Среднее", 20, True, "end")
        text(1218, top-23, "Имитация", 20, True, "middle", BLUE)
        text(1432, top-23, "Перебор", 20, True, "middle", ORANGE)
        add(f'<rect x="{pos(-DELTA):.3f}" y="{top}" width="{pos(DELTA)-pos(-DELTA):.3f}" '
            f'height="{height}" fill="{BAND}"/>')
        for side in (-DELTA, DELTA):
            x = pos(side)
            line(x, top, x, bottom, EDGE, 1.8, "5 4")
            if pairs == ("H-M",):
                text(x, top-22, "−δ" if side < 0 else "+δ", 19, True, "middle", EDGE)
        for t in ticks:
            x = pos(t)
            line(x, top, x, bottom, "#D5E0E7" if t else INK, 1 if t else 2)
            text(x, bottom+26, str(t), 18, not t, "middle")
        for i, pair in enumerate(pairs):
            base = top+180*i
            if i:
                line(40, base, 1532, base, "#A9BCC6")
            for j, year in enumerate(YEARS):
                r = table[pair, year]
                y = base+30+j*60
                if j:
                    line(40, y-30, 1532, y-30, "#E4EBEF", 1)
                text(39, y+7, pair, 21, True)
                text(110, y+7, year, 20)
                text(1088, y+7, label(r["mean_bp"]), 21, True, "end")
                for name, shift, color, col, width in (
                    ("mc6", -6, BLUE, 1218, 5), ("exact6", 7, ORANGE, 1432, 3.5)
                ):
                    a, b = [Q(r[f"{name}_{tail}_bp"]) for tail in ("low","high")]
                    v = y + shift
                    line(pos(a), v, pos(b), v, color, width)
                    for x in (pos(a), pos(b)):
                        line(x, v-4, x, v+4, color, 2.5)
                    text(col, y+7, f"[{label(a)}; {label(b)}]", 20, False, "middle", color)
                dot(pos(Q(r["mean_bp"])), y-6)
        line(LEFT, bottom, RIGHT, bottom, "#9FB4C1")

    scale(("B-M","B-H"), (-60,110), range(-60,101,20), 245, "Келли с бустингом против двух ориентиров")
    scale(("H-M",), (-6,12), (-6,-4,-2,0,2,4,6,8,10,12), 720, "H-M, крупнее")
    text(40, 975, "Два круговых блока по 6 месяцев внутри года. Границы интервала - процентили 2,5% и 97,5%. "
         "Порог соответствует разнице в росте 0,5% за год", 20)
    text(40, 1008, "B - Келли с бустингом, H - Келли с историческим прогнозом, M - Марковиц. "
         "Прежняя условная версия, данные разработки", 20)
    add("</g></svg>")
    return "\n".join(parts)+"\n"
