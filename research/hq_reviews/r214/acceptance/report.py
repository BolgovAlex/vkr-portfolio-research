"""Области доказанного снижения средней потери"""

from .app import fmt, NAMES, WEIGHTS, D


def chart(data):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title"><title id="title">Общая область строгого снижения потери девяти квантилей на 205 месяцах</title><rect width="1040" height="600" fill="#faf9f4"/><g font-family="Arial,sans-serif">'
    ]

    def text(x, y, value, size=17, weight=400, color="#142f3e"):
        parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}">{value}</text>'
        )

    def line(x1, y1, x2, y2, c):
        parts.append(
            f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{c}" stroke-width="1.5"/>'
        )

    text(
        32,
        42,
        "США    /    205 АКТИВНЫХ МЕСЯЦЕВ ПО 28.06.2019    /    3 259 ИСХОДОВ",
        15,
        700,
        "#166052",
    )
    text(32, 91, "Когда сочетание прогнозов снижает ошибку", 32, 700)
    text(
        32,
        127,
        "Цветом показана область меньшей средней потери девяти квантилей против обеих моделей",
        18,
    )
    text(32, 176, "Веса бумаг", 17, 700)
    text(245, 176, "Доля бустинга в прогнозе, %", 17, 700)
    text(815, 176, "Границы, %", 17, 700)
    for i in range(0, 101, 20):
        x = 245 + i * 5.25
        text(x - 7, 207, i, 15)
        line(x, 217, x, 425, "#dbe1da")
    parts.append('<rect x="455" y="218" width="105" height="206" fill="#f3d9ae"/>')
    for i, w in enumerate((*WEIGHTS, "ALL")):
        y = 241 + i * 53
        span = (
            data["areas"]["STRICT"]["NINE"]["interval"]
            if i == 3
            else data["cases"]["STRICT/" + w]["groups"]["NINE"]["interval"]
        )
        low, high = D(span["low"]) * 100, D(span["high"]) * 100
        x1, x2 = 245 + float(low) * 5.25, 245 + float(high) * 5.25
        color = "#075442" if i == 3 else "#27757c"
        text(32, y + 6, NAMES.get(w, "Общая область"), 18, 700 if i == 3 else 400)
        parts.append(
            f'<rect x="{x1:.3f}" y="{y - 6}" width="{x2 - x1:.3f}" height="12" fill="{color}"/>'
        )
        for x in (x1, x2):
            parts.append(
                f'<circle cx="{x:.3f}" cy="{y}" r="6" stroke="{color}" stroke-width="2.5" fill="#faf9f4"/>'
            )
        text(815, y + 6, fmt(low, 3) + " - " + fmt(high, 3), 17, 700 if i == 3 else 400)
    text(
        32,
        467,
        "Границы округлены и не входят в интервалы. Песочным выделен отрезок 40-60%",
        17,
    )
    v = data["areas"]["STRICT"]["NINE"]["control_margin_bp"]
    text(
        32,
        512,
        "На отрезке 40-60% потеря меньше минимум на "
        + fmt(v, 4, "ROUND_FLOOR")
        + " б.п. при всех трех схемах",
        19,
        700,
        "#075442",
    )
    text(
        32,
        561,
        "H - прогноз по истории, B - бустинг. Доходность по их сочетанию не измерялась",
        17,
    )
    return "".join(parts) + "</g></svg>\n"
