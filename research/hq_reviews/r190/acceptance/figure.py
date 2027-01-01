"""Календарь пяти дат с подстановками и годовых окон до декабря 2021 года."""


def chart(months, periods):
    dark, blue, teal, amber, light = (
        "#163548",
        "#235b8c",
        "#157468",
        "#b55420",
        "#e9eff3",
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name desc">',
        '<title id="name">Где подстановка цены влияет на годовой результат</title>',
        '<desc id="desc">Первая дата июль 2019 года. В 28 годовых окнах есть прямые подстановки. Еще два связаны с прежним состоянием</desc>',
        '<rect width="1000" height="580" fill="white"/><g font-family="Arial, sans-serif">',
    ]
    put = out.append

    def text(x, y, value, size=16, color=dark, anchor="start", bold=False):
        put(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{700 if bold else 400}" font-size="{size}" fill="{color}">{value}</text>'
        )

    def box(x, y, w, h, color, rad=3):
        put(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rad}" fill="{color}"/>'
        )

    text(24, 38, "Пять дат с подстановками за 25 лет истории", 27, bold=True)
    text(
        24,
        70,
        "США, 1997-2021. Индексная вселенная, позиции в долях, комиссия 3 б.п. на сторону",
        17,
    )
    text(24, 117, "Закрытия", 17, bold=True)
    text(24, 161, "Годовые окна", 17, bold=True)
    for y, count, n in ((92, 270, 300), (136, 259, 289)):
        w = round(800 * count / n)
        box(165, y, 800, 33, light)
        box(165, y, w, 33, teal)
        box(165 + w, y, 800 - w, 33, "#66518a")
        text(180, y + 23, str(count) + " до первой подстановки", 16, "white", bold=True)
        text(
            165 + (800 + w) / 2,
            y + 23,
            str(n - count) + " FLAT",
            14,
            "white",
            "middle",
            True,
        )
    text(24, 211, "Последние 30 месяцев крупным планом", 21, bold=True)
    text(
        24,
        236,
        "В нижних пяти строках каждый столбец обозначает конец 12-месячного окна",
        16,
    )
    last = [w for w in periods if not w["strict"]]
    for year, x, width in ((2019, 165, 156), (2020, 327, 318), (2021, 651, 318)):
        box(x, 256, width, 28, light)
        text(x + width / 2, 276, str(year), 16, blue, "middle", True)
    for j, key in enumerate(["month", "H", "B", "M", "E", "union"]):
        y = 310 + 32 * j + (9 if j else 0)
        text(
            24,
            y + 18,
            {"month": "Подстановка", "union": "Хотя бы один"}.get(key, key),
            16,
            bold=key in ("union", "month"),
        )
        for i, w in enumerate(last):
            x = 165 + 27 * i
            if j == 0:
                text(x + 11, 303, w["end"][5:7], 13, dark, "middle")
                box(x, y, 22, 25, light)
                if any(months[w["window"] + 11][b] for b in ("H", "B", "M", "E")):
                    put(f'<circle cx="{x + 11}" cy="{y + 12}" r="7" fill="{blue}"/>')
            else:
                direct = w[key] == "DIRECT"
                box(x, y, 22, 25, amber if direct else "#e1e9f4")
                if not direct:
                    text(x + 11, y + 17, "=", 15, blue, "middle", True)
    for x, label, color in [
        (24, "Пропуск в выбранной позиции", blue),
        (342, "Есть подстановка за 12 месяцев", amber),
        (676, "Только прежнее состояние", "#e1e9f4"),
    ]:
        box(x, 523, 17, 17, color)
        if x == 676:
            text(x + 8, 537, "=", 13, blue, "middle", True)
        text(x + 23, 537, label, 15)
    text(
        24,
        568,
        "Доходность окна может зависеть от прежнего решения даже в месяцы с известными ценами",
        16,
    )
    put("</g></svg>")
    return ("\n".join(out) + "\n").encode()
