"""Капитал на опубликованных датах и глубина максимальной просадки"""

from .app import fmt, BOOKS
from datetime import date


def chart(data):
    c = data["cases"]["STRICT"]
    colors = dict(H="#006c68", M="#365ac0", E="#8a6546", B="#c04424")
    labels = dict(H="Келли", B="Келли с бустингом", M="Марковиц", E="Равные веса")
    dates = lambda d: date.fromisoformat(d).toordinal()

    def x(d):
        return 61 + 569 * (dates(d) - dates(c["start"])) / (
            dates(c["end"]) - dates(c["start"])
        )

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title"><title id="title">США. Капитал в тысячах долларов и максимальная просадка по разным частотам до 28 июня 2019 года</title><rect width="1040" height="600" fill="#faf9f5"/><g font-family="Arial,sans-serif">'
    ]

    def text(xx, yy, s, size=16, weight=400, color="#142e3e", anchor="start"):
        parts.append(
            f'<text x="{xx:.2f}" y="{yy:.2f}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{s}</text>'
        )

    def line(xx, yy, x2, y2, col="#dce0db", width=1):
        parts.append(
            f'<path d="M {xx:.2f} {yy:.2f} L {x2:.2f} {y2:.2f}" stroke="{col}" stroke-width="{width}"/>'
        )

    text(32, 42, "Капитал и риск четырех портфелей США", 28, 700)
    text(
        32,
        72,
        "31.12.1996 - 28.06.2019     /     Старт 100 000 USD     /     Комиссия 0,03% на сторону     /     Доли акций",
        17,
    )
    line(32, 91, 1008, 91)
    for k, left in zip(("H", "M", "E", "B"), (32, 252, 486, 736)):
        text(left, 124, k + "   " + labels[k], 17, 700, colors[k])
    text(32, 166, "Капитал на отчетные даты, тыс. USD", 19, 700)
    text(719, 166, "Максимальная просадка, %", 19, 700)
    line(695, 150, 695, 504)
    for a in range(100, 401, 50):
        line(61, 520 - a * 0.8, 630, 520 - a * 0.8)
        text(51, 525 - a * 0.8, str(a), 14, 400, "#465969", "end")
    for d, tag in (
        ("1996-12-31", "12.96"),
        ("2001-12-31", "12.01"),
        ("2006-12-31", "12.06"),
        ("2011-12-30", "12.11"),
        ("2016-12-30", "12.16"),
        ("2019-06-28", "06.19"),
    ):
        text(x(d), 498, tag, 14, 400, "#465969", "middle")
    for i, k in enumerate(("H", "M", "E", "B")):
        b = c["books"][k]
        coords = [
            (x(p["date"]), 520 - float(p["nav_usd"]) * 0.0008) for p in b["points"]
        ]
        for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
            line(x1, y1, x2, y2, colors[k], 2.35)
        for u, v in coords:
            parts.append(
                f'<circle cx="{u:.2f}" cy="{v:.2f}" r="3" fill="{colors[k]}"/>'
            )
        text(
            640,
            [201, 221, 249, 281][i],
            fmt(float(b["nav_usd"]) / 1000, 0),
            15,
            700,
            colors[k],
        )
        yy = 233 + i * 71
        text(719, yy + 11, k, 17, 700, colors[k])
        for off, field, col in (
            (0, "dd_pct", colors[k]),
            (22, "marks_dd_pct", "#c4cbc9"),
        ):
            right = 749 + float(b[field]) * 4.75
            line(749, yy + off, right, yy + off, col, 12)
            text(right + 8, yy + off + 5, fmt(b[field]), 15, 700 if not off else 400)
    text(719, 195, "По месяцам", 15, 700)
    text(829, 195, "/  По точкам слева", 15, 400, "#566971")
    line(32, 516, 1008, 516)
    text(
        32,
        545,
        "Капитал показан на старте, на концах 22 лет и в июне 2019 года. Внутри интервалов оценок на графике нет",
        16,
    )
    text(
        32,
        573,
        "У B редкие отметки скрывают 7,17 п.п. просадки. Для сравнения рисков используем месячные максимумы",
        16,
        700,
    )
    return "".join(parts) + "</g></svg>\n"
