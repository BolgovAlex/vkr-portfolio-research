"""Совместимость цены по книгам и защита суммы пакета"""

from fractions import Fraction


def chart(rows, safe, full):
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Где расход по счету расходится с совместимостью цен</title>',
        '<desc id="detail">Общая граница пакета 29 б.п. на сделку. Для 95 процентов архивного оборота в каждой книге нужны 282 б.п. на сделку</desc>',
        '<rect width="1000" height="580" rx="14" fill="#f3f7fa"/>',
        '<g font-family="Arial,sans-serif">',
    ]
    ink, sub, green, blue, orange = (
        "#112f48",
        "#445c72",
        "#006858",
        "#2e56aa",
        "#a24013",
    )

    def label(x, y, t, size=17, color=ink, weight=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{color}" font-weight="{weight}">{t}</text>'
        )

    def line(x, y, x2, y2, c, w):
        out.append(
            f'<path d="M{x} {y} L{x2} {y2}" stroke="{c}" stroke-width="{w}" stroke-linecap="round"/>'
        )

    label(30, 46, "Как меняется доля совместимого оборота", 30, ink, 700)
    label(
        30,
        79,
        "США, 409 модельных исполнений. Вес сделки рассчитан по цене сигнала",
        19,
        sub,
    )
    cols = [
        ("H", 210, "H  История"),
        ("B", 413, "B  Бустинг"),
        ("M", 616, "M  Марковиц"),
    ]
    label(30, 137, "Допуск на сделку", 17, ink, 700)
    for k, x, name in cols:
        label(x, 137, name, 17, ink, 700)
    label(894, 115, "Расход пакета", 16, ink, 700, "middle")
    label(894, 137, "в пределах 0,25%", 16, ink, 700, "middle")
    for j, (key, title) in enumerate(
        [
            (str(safe), "0,29%"),
            ("per_packet", "По пакету"),
            ("100", "1,00%"),
            (str(full), "2,82%"),
        ]
    ):
        y = 189 + j * 74
        by = {r["book"]: r for r in rows if r["variant"] == key}
        label(30, y + 1, title, 20, ink, 700)
        for k, x, name in cols:
            a = float(Fraction(by[k]["share"])) * 100
            col = green if a >= 95 else blue
            label(x, y, format(a, ".2f").replace(".", ",") + "%", 20, col, 700)
            line(x, y + 18, x + 160, y + 18, "#d4dfeb", 9)
            line(x, y + 18, x + 1.6 * a, y + 18, col, 9)
            line(x + 152, y + 9, x + 152, y + 27, ink, 2)
        n = sum(r["in_budget"] for r in by.values())
        label(894, y + 8, f"{n} из 36", 21, green if n == 36 else orange, 700, "middle")
    line(30, 459, 966, 459, "#c4d6e2", 1)
    label(
        30,
        493,
        "Засечка на полосе показывает 95% оборота. Справа число пакетов с гарантией до торгов",
        17,
    )
    label(
        30,
        524,
        "Во второй строке для каждого сигнала взят его максимальный допустимый предел",
        17,
        sub,
    )
    label(
        30,
        553,
        "Цены с комиссией сравниваются с отметкой сигнала. Исполнение по новым ценам неизвестно",
        16,
        sub,
    )
    return "\n".join(out + ["</g></svg>", ""])
