"""В двух диапазонах сравнить состав покупок на одной денежной шкале"""


def chart(rows):
    x = {z["case"]: z for z in rows}
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Покупки после полных продаж TEST</title><desc id="detail">На 1% в H и B можно снять меньше акций. На 5% оптимум также меняет состав. В M сокращений нет</desc>',
        '<rect width="1000" height="580" rx="14" fill="#f7f9fa"/>',
        '<g font-family="Arial,sans-serif">',
    ]
    navy = "#142e46"
    muted = "#43596c"
    green = "#08786f"
    blue = "#265c98"
    pale = "#d6e0e8"

    def text(a, b, s, size=17, c=navy, bold=400, anchor="start"):
        parts.append(
            f'<text x="{a}" y="{b}" font-size="{size}" fill="{c}" text-anchor="{anchor}" font-weight="{bold}">{s}</text>'
        )

    def box(a, b, w, h, c):
        if w:
            parts.append(f'<rect x="{a}" y="{b}" width="{w}" height="{h}" fill="{c}"/>')

    def money(u):
        return f"{u // 1000000},{u % 1000000 // 10000:02d}"

    text(32, 44, "Сколько покупок можно сохранить", 31, navy, 700)
    text(
        32,
        77,
        "Учебный счет TEST после полных продаж. Стоимость акций по ценам сигнала, USD",
        19,
        muted,
    )
    for a, c, name in [
        (32, blue, "Общий множитель"),
        (265, green, "Дополнительно при выборе по бумагам"),
        (690, pale, "Необходимое сокращение"),
    ]:
        box(a, 101, 17, 17, c)
        text(a + 26, 116, name, 17)
    for a, name in (
        (32, "Сдвиг"),
        (114, "Метод"),
        (210, "Состав суммы"),
        (713, "Сохранено"),
        (848, "Разница"),
        (964, "Снято"),
    ):
        text(a, 160, name, 16, muted, 600, "end" if a > 400 else "start")
    for j, r in enumerate((100, 500)):
        y = 177 + j * 165
        box(30, y - 9, 940, 1, "#b7c9d4")
        text(32, y + 30, f"±{r // 100}%", 22, navy, 700)
        for i, m in enumerate("HBM"):
            row = x[f"{m}/full/{r}"]
            b = y + i * 48
            text(132, b + 29, m, 21, navy, 700)
            a = 210
            for key, c in (("common", blue), ("extra", green), ("cut", pale)):
                stop = 210 + round(
                    sum(
                        row[k]
                        for k in {
                            "common": ["common"],
                            "extra": ["common", "extra"],
                            "cut": ["original"],
                        }[key]
                    )
                    * 400
                    / 660000000
                )
                box(a, b + 9, stop - a, 25, c)
                a = stop
            for z, k, c in [
                (713, "exact", navy),
                (848, "extra", green),
                (964, "cut", muted),
            ]:
                text(
                    z,
                    b + 29,
                    ("+" if k == "extra" and row[k] else "") + money(row[k]),
                    20,
                    c,
                    700 if k != "cut" else 400,
                    "end",
                )
    text(
        32,
        521,
        "При ±1% в H и B сохраняются еще по три акции. При ±5% три акции заменяют одну другую.",
        18,
        navy,
        600,
    )
    text(
        32,
        553,
        "H - исторический Келли, B - Келли с бустингом, M - Марковиц. Разница измеряет объем покупок.",
        17,
        muted,
    )
    return "\n".join(parts + ["</g></svg>", ""])
