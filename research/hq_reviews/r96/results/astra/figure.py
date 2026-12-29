"""Один рисунок для защиты с раздельными шкалами прогноза и роста"""

from html import escape

INK, GRAY = "#102a43", "#405875"
TEAL, RUST = "#006c67", "#a43217"


def fmt(x, digits=2, sign=False):
    return format(x, ("+" if sign else "") + f".{digits}f").replace(".", ",")


def figure(groups, money):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="760" '
             'viewBox="0 0 1440 760" role="img" aria-labelledby="title description">',
             '<title id="title">Бустинг и исторический прогноз на одних датах</title>',
             '<desc id="description">На всех датах бустинг чаще угадывает порядок, '
             'но имеет большую ошибку Брайера и меньший рост обоих сравнений. '
             'При отборе по трем счетам знаки порядка и роста меняются</desc>',
             '<rect width="1440" height="760" fill="white"/>',
             '<g font-family="DejaVu Sans, Arial, sans-serif">']

    def label(x, y, msg, size=22, color=INK, bold=False, align="start"):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
                     f'font-weight="{700 if bold else 400}" fill="{color}">{escape(msg)}</text>')

    def line(x1, y1, x2, y2, color, width=2):
        parts.append(f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{color}" stroke-width="{width}"/>')

    label(42, 59, "Как отбор дат меняет оценку бустинга", 39, bold=True)
    label(42, 104, "США, 2019-2021. Разности B минус H и B минус M на одинаковых датах", 25, GRAY)
    line(42, 135, 780, 135, "#286287", 4)
    line(822, 135, 1398, 135, "#65528d", 4)
    label(42, 171, "ПРОГНОЗ  /  B-H", 21, "#286287", True)
    label(822, 171, "РОСТ СЧЕТА  /  лог. б.п. за интервал", 21, "#65528d", True)
    columns = [(365, "Порядок", "п.п., выше лучше", 4, 2),
               (648, "Ошибка Брайера", "ниже лучше", 0.004, 6),
               (958, "B-H", "выше лучше", 20, 2),
               (1255, "B-M", "выше лучше", 20, 2)]
    for x, name, subtitle, _, _ in columns:
        label(x, 222, name, 25, INK, True, "middle")
        label(x, 255, subtitle, 20, GRAY, align="middle")
    label(42, 222, "Интервалы", 24, bold=True)
    label(42, 255, "по трем счетам", 20, GRAY)
    for i, (tag, name, field) in enumerate([("ALL", "Все", "mean_bp"),
                                           ("THREE", "В отборе", "selected_mean_bp"),
                                           ("OMITTED", "Вне отбора", "omitted_mean_bp")]):
        y = 332+108*i
        f = groups[tag]
        if i != 1:
            parts.append(f'<rect x="30" y="{y-55}" width="1380" height="106" fill="#f1f5f9"/>')
        label(42, y-10, name, 24, INK, True)
        label(42, y+25, f'{f["dates"]} '+("даты" if i != 2 else "дат"), 22, GRAY)
        values = [f["gap_pp"], f["brier_gap"], money["B-H"][field], money["B-M"][field]]
        for j, ((x, _, _, bound, digits), value) in enumerate(zip(columns, values)):
            favorable = value < 0 if j == 1 else value > 0
            color = TEAL if favorable else RUST
            label(x, y-5, fmt(value, digits, True), 26, color, True, "middle")
            base = x-110 if j == 1 else x
            end = base+round(float(value)/bound*(220 if j == 1 else 110), 2)
            line(x-110, y+20, x+110, y+20, "#c8d3df", 3)
            line(base, y+20, end, y+20, color, 12)
            line(base, y+9, base, y+31, INK)
    for (x, *_), scale in zip(columns, [("-4", "0", "+4"), ("0", "", "0,004"),
                                       ("-20", "0", "+20"), ("-20", "0", "+20")]):
        for j, mark in enumerate(scale):
            if mark:
                label(x+110*(j-1), 629, mark, 18, GRAY, align="middle")
    label(42, 680, "Лучше у B", 21, TEAL, True)
    label(235, 680, "Хуже у B", 21, RUST, True)
    label(445, 680, "Отбор требует известного вклада акций у всех трех счетов", 21)
    label(42, 725, "Порядок и ошибка рассчитаны по известным парам. Архивные счета условны, даты имеют равный вес", 21, GRAY)
    return "\n".join(parts+["</g>", "</svg>", ""])
