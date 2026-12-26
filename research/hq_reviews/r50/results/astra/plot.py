"""Рисунок для главы по рассчитанным разностям B-M"""

from decimal import Decimal


def figure(windows, deletion):
    w = [r for r in windows if r["pair"] == "B-M"]
    d = {s: [r for r in deletion if r["pair"] == "B-M" and r["scheme"] == s]
         for s in ("ANY", "UP_TO_TWO", "ONE")}
    navy, gray, teal, amber = "#17334d", "#42596b", "#00796e", "#b34925"
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="760" viewBox="0 0 1440 760">',
             '<title>Устойчивость разности логарифмических приростов B-M</title>',
             '<desc>PREFIX_R25_R33. Слева границы по окнам, справа минимумы после исключения вкладов</desc>',
             '<rect width="1440" height="760" fill="white"/>',
             '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, text, size=20, color=navy, weight=400, anchor="start"):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                     f'font-weight="{weight}" fill="{color}">{text}</text>')

    def line(x1, y1, x2, y2, color, width: float = 1, dash="none"):
        parts.append(f'<path d="M{x1} {y1}L{x2} {y2}" stroke="{color}" stroke-width="{width}" '
                     f'stroke-dasharray="{dash}"/>')

    def ordinate(value):
        return 485 - Decimal("0.8") * Decimal(value)

    def points(x0, rows, key):
        return " ".join(f"{x0+15*i},{ordinate(row[key]):.4f}" for i, row in enumerate(rows))

    def curve(x0, rows, key, color, dash="none"):
        parts.append(f'<polyline points="{points(x0, rows, key)}" fill="none" stroke="{color}" '
                     f'stroke-width="3.5" stroke-linejoin="round" stroke-dasharray="{dash}"/>')

    label(51, 52, "Келли с бустингом и Марковиц", 36, navy, 700)
    label(52, 89, "Разность логарифмических приростов, б.п.   |   США   |   31.12.2019 - 28.02.2020", 22, gray)
    line(52, 113, 1388, 113, "#aabbc7")
    label(52, 156, "Все непрерывные отрезки", 26, navy, 700)
    label(765, 156, "После исключения дневных вкладов", 26, navy, 700)
    label(52, 189, "Диапазон от минимума до максимума", 20, gray)
    label(765, 189, "Минимум для точного числа исключений", 20, gray)
    for x0, start, ticks in ((94, 1, (1, 5, 10, 15, 20, 25, 30, 35, 40)),
                              (802, 0, (0, 5, 10, 15, 20, 25, 30, 35, 39))):
        for tick in range(-200, 301, 100):
            y = ordinate(tick)
            line(x0, y, x0+585, y, "#6b8292" if tick == 0 else "#d7e1e6", 2 if tick == 0 else 1)
            label(x0-10, y+6, str(tick), 17, gray, anchor="end")
        for tick in ticks:
            x = x0+15*(tick-start)
            label(x, 671, str(tick), 17, gray, anchor="middle")
    parts.append(f'<polygon points="{points(94, w, "best_bp")} '
                 + " ".join(reversed(points(94, w, "worst_bp").split()))
                 + '" fill="#cfeae5" fill-opacity="0.8"/>')
    curve(94, w, "best_bp", teal)
    curve(94, w, "worst_bp", navy)
    threshold = w[0]["stable_from"]
    x = 94 + 15*(threshold-1)
    line(x, 245, x, 645, amber, 2, "6 5")
    label(x+12, 377, f"От {threshold} переходов", 18, navy, 700)
    label(x+12, 399, "минимум выше нуля", 17, navy)
    label(385, 711, "Длина отрезка, переходов", 20, navy, 600, "middle")
    for s, color, dash, x, text in (("ANY", amber, "none", 795, "Любые дни"),
                                    ("UP_TO_TWO", teal, "8 4", 970, "До двух блоков"),
                                    ("ONE", navy, "3 3", 1185, "Один блок")):
        rows = d[s]
        curve(802, rows, "min_bp", color, dash)
        line(x, 218, x+29, 218, color, 3.5, dash)
        label(x+36, 224, text, 17, color, 600)
        k = rows[0]["min_reversal_k"]
        cx, cy = 802+15*k, ordinate(rows[k]["min_bp"])
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="6" fill="{color}" stroke="white" stroke-width="1"/>')
        if s == "ANY":
            label(cx-20, cy+21, str(k), 20, color, 700)
        else:
            label(cx+10, cy-19, str(k), 20, color, 700)
    label(1095, 711, "Число исключенных переходов", 20, navy, 600, "middle")
    label(52, 745, "Данные разработки. Точки справа отмечают первый строгий разворот знака. Торговые решения не менялись", 18, gray)
    return "\n".join(parts + ["</g></svg>", ""])
