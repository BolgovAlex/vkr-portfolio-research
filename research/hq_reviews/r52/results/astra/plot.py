"""Матрица необходимых цен и вариантов замены при единичной стоимости"""

from xml.sax.saxutils import escape

from source import check


def figure(keys, out):
    prices = [k for k in sorted(keys) if k.startswith("P:")]
    ink, gray, teal, amber = "#102e49", "#415c71", "#006e70", "#bf5515"
    width, height = 1720, 800
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
           '<title>Какие цены нужны для доказательства выводов на 28.02.2020</title>',
           '<desc>Общие и взаимозаменяемые котировки в минимальных наборах. Права не требуются</desc>',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, text, size=22, color=ink, weight=400, align="start"):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{color}">{escape(text)}</text>')

    def tile(x, y, status):
        if status == "choice":
            svg.append(f'<path d="M{x} {y-20}l20 20 -20 20 -20 -20Z" fill="{amber}"/>')
        else:
            fill = teal if status == "required" else "#e2ebf0"
            svg.append(f'<rect x="{x-20}" y="{y-20}" width="40" height="40" rx="6" fill="{fill}"/>')
            if status == "required":
                svg.append(f'<circle cx="{x}" cy="{y}" r="5" fill="white"/>')

    label(48, 61, "Какие котировки определяют вывод о портфелях", 40, ink, 700)
    label(49, 105, "США   |   Составы на 03.02.2020   |   Цены закрытия 28.02.2020   |   Данные разработки", 25, gray)
    for x, status, caption in [(69, "required", "Нужна во всех решениях строки"),
                               (521, "choice", "Можно выбрать из группы в этой строке"),
                               (1151, "unused", "В минимальный набор не входит")]:
        tile(x, 162, status)
        label(x+35, 170, caption, 23)
    for i, k in enumerate(prices):
        label(273+57*i, 242, keys[k].symbol, 19, gray, 700, "middle")
    label(1609, 242, "Цен", 22, gray, 700, "middle")
    for group, goal in enumerate(("FIVE", "LEAD")):
        y0 = 291+204*group
        heading = ("Порядок трех книг и положительный вклад второго пакета в каждой" if goal == "FIVE"
                   else "Только первое место Келли с бустингом")
        label(49, y0, heading, 25, ink, 700)
        for j, mode in enumerate(("OPEN", "BAND20")):
            y = y0+53+69*j
            label(50, y+8, mode, 22, gray, 700)
            sets = {r["keys"] for r in out["margins"] if r["goal"] == goal and r["mode"] == mode}
            if not sets:
                label(258, y+8, "Нет допустимой оценки", 21, gray)
                continue
            fixed = [set(s.split()) for s in sets]
            check(all(s <= set(prices) for s in fixed), "price chart")
            joint, union = set.intersection(*fixed), set.union(*fixed)
            for i, k in enumerate(prices):
                tile(273+57*i, y, "required" if k in joint else "choice" if k in union else "unused")
            n = len(fixed[0])
            label(1609, y+9, str(n), 32, ink, 700, "middle")
            if union != joint:
                label(1609, y+34, f"{n-len(joint)} из {len(union-joint)} на выбор", 17, amber, 700, "middle")
    label(49, 710, "OPEN допускает любые неотрицательные цены в центах. BAND20 ограничивает их диапазоном от 80% до 120% цены 03.02", 23, gray)
    label(49, 755, "Если подтверждение права стоит больше нуля, дешевле всего доказать каждый из этих выводов по одним ценам", 23, ink, 600)
    return "\n".join(svg+["</g></svg>", ""])
