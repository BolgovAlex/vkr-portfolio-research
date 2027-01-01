"""Сопоставление двух способов устранить превышение на учебном счете"""

from decimal import Decimal as D


def chart(t):
    base = [r for r in t["summary"] if r["bp"] == 10 and r["points"] > 1]
    examples = [r for r in t["choices"] if r["key"] == "H/full/caps/10"]
    navy = "#112e44"
    grey = "#415f73"
    green = "#006859"
    rust = "#9b401c"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="title description">',
        '<title id="title">Устранение превышения на учебном счете H</title>',
        '<desc id="description">Продажа одной акции или минимальный внешний взнос. Запас переоценки после продажи больше.</desc>',
        '<rect width="1000" height="580" fill="#ffffff"/><g font-family="Arial, Helvetica, sans-serif">',
    ]

    def text(x, y, value, size=17, c=navy, bold=False, anchor="start"):
        svg.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{c}" font-weight="{700 if bold else 400}">{value}</text>'
        )

    def box(x, y, w, h, fill):
        svg.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}"/>'
        )

    def form(n, digits):
        return f"{n:.{digits}f}".replace(".", ",")

    text(
        32,
        34,
        "УЧЕБНЫЙ СЧЕТ TEST    /    ИСТОРИЧЕСКИЙ КЕЛЛИ    /    ЛИМИТ НА БУМАГУ 10%",
        15,
        grey,
        True,
    )
    text(32, 77, "Вернуться под лимит можно с разным запасом", 32, navy, True)
    text(
        32,
        112,
        "В портфеле 33 акции TEST_C на 100,65 USD при капитале 995,155881 USD",
        20,
    )
    text(
        32,
        140,
        "Допустимая уступка цены продажи 0,10%. Комиссия 0,03%. Оставшиеся акции оценены по прежним ценам",
        16,
        grey,
    )
    for n, r in enumerate(examples):
        x = 32 + n * 477
        color = rust if n else green
        box(x, 166, 459, 245, "#fff1e9" if n else "#e8f4f0")
        text(
            x + 21,
            204,
            "Внести " + form(D(r["deposit"]) / 1000000, 2) + " USD"
            if n
            else "Продать одну акцию",
            24,
            color,
            True,
        )
        text(
            x + 21,
            236,
            "Все 33 акции остаются в портфеле"
            if n
            else "Останется 32 акции по 3,05 USD",
            18,
        )
        text(
            x + 21,
            264,
            "Пополнение увеличит капитал и кассу"
            if n
            else "Выручка 3,049085 USD еще к получению",
            17,
        )
        text(x + 21, 308, "Запас переоценки", 16, grey)
        text(x + 21, 356, form(D(r["radius"]) * 100, 6) + "%", 40, color, True)
        text(x + 21, 388, "Первым ограничивает " + r["binding"], 17)
    cases = sum(r["effect"] == "SMALLER" for r in base)
    text(
        32,
        453,
        f"В {cases} из {len(base)} сравнений минимальный взнос для наименьших продаж оставил меньший запас",
        18,
        navy,
        True,
    )
    text(
        32,
        481,
        "В сравнении участвуют восемь путей одного сигнала и два правила выхода из неактивных выпусков",
        16,
        grey,
    )
    text(
        32,
        516,
        "Запас показывает, на сколько процентов может измениться цена каждой оставшейся бумаги",
        17,
    )
    text(
        32,
        542,
        "в любую сторону без нарушения лимитов. Обе оценки предполагают полное исполнение выбранных продаж",
        16,
    )
    svg.append("</g></svg>")
    return ("\n".join(svg) + "\n").encode()
