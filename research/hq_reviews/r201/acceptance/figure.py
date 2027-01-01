"""Число задач со всем объемом по четырем размерам"""


def chart(summary):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Полный объем в пределах ценового бюджета</title><desc id="detail">210 из 288 задач с полным объемом по совместным границам, 61 невозможна и 17 открыты</desc>',
        '<rect width="1000" height="580" rx="14" fill="#f5f8fa"/>',
        '<g font-family="Arial,sans-serif">',
    ]
    navy = "#133049"
    muted = "#40566c"
    green = "#04786c"
    blue = "#335d92"
    pale = "#d7e0e6"
    amber = "#e6ac39"

    def text(a, b, s, size=17, c=navy, bold=400, anchor="start"):
        parts.append(
            f'<text x="{a}" y="{b}" font-size="{size}" fill="{c}" text-anchor="{anchor}" font-weight="{bold}">{s}</text>'
        )

    def box(a, b, w, h, c):
        if w:
            parts.append(f'<rect x="{a}" y="{b}" width="{w}" height="{h}" fill="{c}"/>')

    total = summary[0]
    text(32, 44, "Можно ли получить весь заказ в пределах 10 б.п.", 31, navy, 700)
    text(
        32,
        76,
        "Nasdaq, 21 июня 2012 года. На каждый размер 72 задачи. Комиссия 3 б.п. входит в бюджет",
        18,
        muted,
    )
    for a, c, name in [
        (32, blue, "Полностью уже при p₀"),
        (262, green, "Дополнительно при лимите"),
        (545, amber, "Неизвестно"),
        (710, pale, "Полный объем исключен"),
    ]:
        box(a, 107, 17, 17, c)
        text(a + 26, 122, name, 17)
    for a, name in (
        (32, "Акций"),
        (170, "Число задач"),
        (736, "Всего"),
        (847, "Прирост"),
        (964, "Открыто"),
    ):
        text(a, 170, name, 16, muted, 600, "end" if a > 520 else "start")
    for j, row in enumerate(summary[3:]):
        y = 189 + j * 59
        text(32, y + 23, f"{row['group']:,}".replace(",", " "), 21, navy, 700)
        a = 170
        increase = row["full_pass"] - row["baseline_pass"]
        for n, c in (
            (row["baseline_pass"], blue),
            (increase, green),
            (row["full_unknown"], amber),
            (row["full_fail"], pale),
        ):
            box(a, y, n * 7, 30, c)
            a += n * 7
        for z, num, c in [
            (736, row["full_pass"], navy),
            (847, "+" + str(increase), green),
            (964, row["full_unknown"], muted),
        ]:
            text(z, y + 23, num, 20, c, 700, "end")
    box(30, 426, 940, 1, "#b7c9d4")
    text(
        32,
        468,
        f"Весь объем подтвержден в {total['full_pass']} из 288 задач, при исходной цене в {total['baseline_pass']}",
        24,
        navy,
        700,
    )
    text(
        32,
        509,
        "Цена p₀ - лучшая встречная цена сигнала. Успех требует всех акций при каждой задержке.",
        18,
        muted,
    )
    text(
        32,
        544,
        "Одна сессия, три акции, задержки 0, 100 и 1 000 мс. Это границы модели по агрегатам.",
        18,
        muted,
    )
    return "\n".join(parts + ["</g></svg>", ""])
