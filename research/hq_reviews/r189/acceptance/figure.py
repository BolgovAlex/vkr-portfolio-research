"""Дневной путь одного счета и все старты на одном календаре."""

from datetime import date
from decimal import Decimal as D


def chart(events, segment):
    row = next(r for r in events if r["book"] == "M1" and r["window"] == 10)
    navy, blue, teal, orange, brick = (
        "#17364a",
        "#1c548d",
        "#146955",
        "#994400",
        "#94233d",
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="732" viewBox="0 0 1000 732" role="img" aria-labelledby="name desc">',
        '<title id="name">Годовая прибыль и просадка на пути</title>',
        '<desc id="desc">Марковиц с единичным штрафом, капитал с февраля 2018 года. Таблица максимальных просадок у четырех счетов в тринадцати окнах</desc>',
        '<rect width="1000" height="732" fill="white"/><g font-family="Arial, sans-serif">',
    ]
    put = out.append

    def text(x, y, value, size=16, color=navy, anchor="start", bold=False):
        put(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{700 if bold else 400}" font-size="{size}" fill="{color}">{value}</text>'
        )

    def line(x, y, x1, y1, color="#dce4e8", extra=""):
        put(f'<line x1="{x}" y1="{y}" x2="{x1}" y2="{y1}" stroke="{color}" {extra}/>')

    def num(value, precision=2):
        return f"{D(value):.{precision}f}".replace(".", ",")

    def x(day):
        return round(
            79
            + 880
            * (date.fromisoformat(day) - date.fromisoformat(row["start"])).days
            / (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days,
            2,
        )

    def y(usd):
        return round(93 + 234 * (125 - float(usd) / 1000) / 25, 2)

    text(
        24, 33, "Как счет M1 закончил год в плюсе после падения от пика", 25, bold=True
    )
    text(24, 62, "Оценка капитала в тыс. USD, 01.02.2018 - 01.02.2019", 17)
    for val in range(100, 126, 5):
        h = y(1000 * val)
        line(79, h, 959, h)
        text(65, h + 5, str(val), 15, anchor="end")
    points = " ".join(f"{x(r['date'])},{y(r['nav_usd'])}" for r in segment)
    line(
        79,
        y(row["start_nav_usd"]),
        959,
        y(row["start_nav_usd"]),
        "#6997a4",
        'stroke-dasharray="5 5"',
    )
    put(
        f'<polyline points="{points}" stroke="{blue}" stroke-width="2.8" stroke-linejoin="round" fill="none"/>'
    )
    for col, name, color in (
        ("start", "Старт", blue),
        ("end", "Итог", teal),
        ("peak", "Пик", navy),
        ("trough", "Дно", brick),
    ):
        px = x(row[col])
        py = y(row[col + "_nav_usd"])
        put(f'<circle cx="{px}" cy="{py}" r="5" fill="{color}" stroke="white" />')
        anchor = {"end": "end", "start": "start"}.get(col, "middle")
        text(
            px,
            py - 48 if col == "start" else py + 27 if col == "trough" else py - 14,
            name + " " + num(D(row[col + "_nav_usd"]) / 1000),
            16,
            color,
            anchor,
            True,
        )
        text(
            px, 355, date.fromisoformat(row[col]).strftime("%d.%m.%y"), 15, navy, anchor
        )
    text(
        24,
        392,
        "Итог от старта  +" + num(-D(row["loss_pct"])) + "%",
        17,
        teal,
        bold=True,
    )
    text(
        341,
        392,
        "Падение от старта  " + num(row["from_start_pct"]) + "%",
        17,
        blue,
        bold=True,
    )
    text(
        680,
        392,
        "Просадка от пика  " + num(row["drawdown_pct"]) + "%",
        17,
        brick,
        bold=True,
    )
    line(24, 416, 975, 416)
    text(24, 449, "Просадка от пика в каждом окне, %", 21, bold=True)
    text(
        24, 475, "Сверху указан месяц старта. Каждое окно охватывает 12 интервалов", 16
    )
    for j, b in enumerate(("H", "M1", "M3", "M10")):
        top = 516 + 37 * j
        text(24, top + 22, b, 16, navy, bold=True)
        for r in (v for v in events if v["book"] == b):
            left = 76 + 69 * r["window"]
            if j == 0:
                text(
                    left + 32,
                    505,
                    date.fromisoformat(r["start"]).strftime("%m.%y"),
                    15,
                    navy,
                    "middle",
                )
            bg, fg = (
                ("#f8dce2", brick)
                if D(r["loss_pct"]) > 0
                else ("#ffebcc", orange)
                if r["gain_with_drop"]
                else ("#e3f2ef", teal)
            )
            put(
                f'<rect x="{left}" y="{top}" width="65" height="33" rx="3" fill="{bg}"/>'
            )
            text(left + 32, top + 22, num(r["drawdown_pct"], 1), 16, fg, "middle", True)
    for left, bg, label in [
        (24, "#e3f2ef", "Рост, просадка ниже 10%"),
        (306, "#ffebcc", "Рост, просадка от 10%"),
        (576, "#f8dce2", "Убыток к концу срока"),
    ]:
        put(f'<rect x="{left}" y="678" width="20" height="16" rx="2" fill="{bg}"/>')
        text(left + 26, 692, label, 15)
    text(
        24,
        720,
        "США, M03 R2. Данные разработки. Соседние окна имеют 11 общих интервалов",
        15,
    )
    put("</g></svg>")
    return ("\n".join(out) + "\n").encode()
