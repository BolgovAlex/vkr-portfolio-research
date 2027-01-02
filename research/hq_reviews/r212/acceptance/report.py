"""Сопоставление экономического эффекта и двух ограничений"""

from .app import select, span, LIMIT


def chart(rows):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title"><title id="title">Комиссия 0,10% на сторону за 270 месяцев. Рост Келли относительно Марковица ниже порога, относительно равных весов превышен оборот</title><rect width="1040" height="600" fill="#faf9f4"/><g font-family="Arial,sans-serif">'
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
        "США    /    31.12.1996 - 28.06.2019    /    270 МЕСЯЦЕВ    /    КОМИССИЯ 0,10% НА СТОРОНУ",
        15,
        700,
        "#166052",
    )
    text(32, 94, "Что остается от преимущества после комиссии", 32, 700)
    text(
        32,
        130,
        "Рост за год относительно второй стратегии. Справа - разность годового оборота и просадок",
        18,
    )
    pairs = ["H-M", "B-H", "H-E"]
    for x, label in (
        (32, "Пара"),
        (145, "Относительный рост, %"),
        (551, "Оборот, п.п."),
        (795, "Просадка, п.п."),
    ):
        text(x, 184, label, 17, 700)
    origin = 384
    text(origin - 5, 210, "0", 15)
    text(origin + 85, 210, "0,5", 15, 700, "#8e4a06")
    text(551, 210, "Предел +25", 15)
    text(795, 210, "Предел +5", 15)
    for i, pair in enumerate(pairs):
        r = select(rows, pair, 10, False)
        y = 250 + i * 82
        line(32, y - 28, 1008, y - 28, "#dbe1da")
        text(32, y + 10, pair, 22, 700)
        v = (float(r["year_pct_low"]) + float(r["year_pct_high"])) / 2
        x = origin + v * 190
        color = "#126655" if v > 0 else "#993922"
        parts.append(
            f'<rect x="{min(x, origin):.2f}" y="{y - 11}" width="{abs(x - origin):.2f}" height="15" rx="3" fill="{color}"/>'
        )
        text(145, y + 29, span(r, "year_pct", 4), 17, 600)
        for x, key, status in (
            (551, "turnover_pp", "turnover"),
            (795, "drawdown_pp", "drawdown"),
        ):
            text(x, y + 1, span(r, key), 17)
            text(
                x,
                y + 29,
                "Лимит " + LIMIT[r[status]],
                16,
                700,
                "#126655" if r[status] == "PASS" else "#993922",
            )
    for x, color in ((origin, "#587483"), (origin + 95, "#bc670c")):
        line(x, 220, x, 450, color)
    text(
        32,
        492,
        "H - исторический Келли, M - Марковиц R131, B - Келли с бустингом, E - равные веса",
        17,
    )
    text(
        32,
        532,
        "Полосы показывают середины расчетных диапазонов. Порог роста за год отмечен охрой",
        17,
    )
    text(
        32,
        565,
        "Доли после затрат зафиксированы. Статистический вывод при новом тарифе неизвестен",
        17,
    )
    return "".join(parts) + "</g></svg>\n"
