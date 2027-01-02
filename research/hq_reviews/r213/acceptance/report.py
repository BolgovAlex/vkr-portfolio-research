"""Различие между капиталом и деньгами для вывода"""

from .app import span, number, D, ROUND_CEILING


def chart(r):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title"><title id="title">Вывод 80% последней оценки возможен при поступлении примерно трех четвертей выручки</title><rect width="1040" height="600" fill="#f7f8f6"/><g font-family="Arial,sans-serif">'
    ]

    def text(x, y, value, size=17, weight=400, color="#142f3e"):
        parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}">{value}</text>'
        )

    def rect(x, y, w, h, color):
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}"/>')

    text(
        32,
        40,
        "США    /    28 ИЮНЯ 2019    /    ВЫХОД ПО ОТМЕТКЕ    /    КОМИССИЯ 0,10%",
        16,
        700,
        "#136755",
    )
    text(32, 90, "Сколько денег можно вывести после продажи", 32, 700)
    text(32, 126, "Цель вывода равна 80% оценки перед продажей. Все суммы в USD", 18)
    for i, side in enumerate(("left", "right")):
        b = r[side]
        y = 177 + 115 * i
        text(32, y, "Келли" if i == 0 else "Марковиц", 20, 700)
        for x, key, label in (
            (197, "cash_usd", "Касса"),
            (456, "due_usd", "Чистая выручка"),
            (744, "after_usd", "Итог при полном расчете"),
        ):
            if not i:
                text(x, y, label, 17, 600)
            text(x, y + 30, span(b[key]), 16)
        rect(32, y + 51, 976, 21, "#a2d4c7")
        w = 976 * float(b["cash_usd"]["low"]) / float(b["after_usd"]["low"])
        rect(32, y + 51, w, 21, "#11675b")
        pos = 32 + 976 * 0.8 * float(b["nav_usd"]["low"]) / float(b["after_usd"]["low"])
        rect(pos - 2, y + 41, 4, 40, "#9f4d0e")
    for x, label, col in (
        (32, "Касса до зачисления", "#11675b"),
        (315, "К получению", "#a2d4c7"),
        (540, "Цель вывода", "#9f4d0e"),
    ):
        rect(x, 398, 16, 16, col)
        text(x + 26, 412, label, 16)
    rect(32, 444, 976, 80, "#e3ece8")
    pct = number(
        max(
            D(r[k]["withdrawals"]["80"]["required_fraction"]) for k in ("left", "right")
        )
        * 100,
        ROUND_CEILING,
    )
    text(
        50,
        478,
        "На обоих счетах для вывода 80% оценки достаточно получить "
        + pct
        + "% чистой выручки",
        19,
        700,
    )
    text(
        50,
        507,
        "Длина полосы равна итогу каждого счета при полном расчете. Доли на двух счетах почти совпадают",
        16,
    )
    text(
        32,
        564,
        "Условная продажа на дробных долях. Даты и фактические суммы зачисления неизвестны",
        17,
    )
    return "".join(parts) + "</g></svg>\n"
