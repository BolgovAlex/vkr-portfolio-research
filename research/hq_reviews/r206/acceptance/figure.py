"""Доля исходного оборота при доступном решении и полной информации"""


def chart(rows):
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Предел совместимости по стоимости исполненных акций</title>',
        '<desc id="detail">До торгов доступны два правила. Даже при полном знании цен и дробном выборе ни одна книга не достигает 95 процентов</desc>',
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

    label(30, 46, "Какую долю оборота допускают лимитные цены", 30, ink, 700)
    label(
        30,
        80,
        "Ограничение расходов на каждом сигнале - 0,25% капитала. Цель - 95% оборота каждой книги",
        18,
        sub,
    )
    cols = [(310, "H  История"), (537, "B  Бустинг"), (764, "M  Марковиц")]
    for x, name in cols:
        label(x, 125, name, 19, ink, 700)
    label(30, 125, "До торгов", 19, green, 700)
    line(30, 264, 962, 264, "#c1d3e2", 1)
    label(30, 300, "После открытия цен", 19, blue, 700)
    for k, title, y, col in [
        ("common", "Общий процент", 166, green),
        ("equal", "Равные суммы", 223, green),
        ("maximum", "Лучший набор строк", 340, blue),
        ("fractional", "Дробная граница", 397, blue),
    ]:
        label(30, y + 7, title, 19, ink)
        for (x, _), r in zip(cols, rows):
            v = float(r[k + "_share"]) * 100
            line(x, y + 21, x + 178, y + 21, "#d4dfeb", 9)
            line(x, y + 21, x + 1.78 * v, y + 21, col, 9)
            line(x + 169.1, y + 12, x + 169.1, y + 30, orange, 2)
            label(x, y + 4, format(v, ".2f").replace(".", ",") + "%", 19, col, 700)
    line(30, 456, 962, 456, "#c1d3e2", 1)
    label(
        30,
        491,
        "Засечка показывает 95%. Оборот взвешен по стоимости акций в момент сигнала",
        17,
    )
    label(
        30,
        522,
        "Для верхних границ разрешено знать все цены заранее, для дробной еще и делить строки",
        17,
        sub,
    )
    label(
        30,
        553,
        "США, 36 решений. Архивные цены не гарантируют исполнение заявок по другим лимитам",
        16,
        sub,
    )
    return "\n".join(out + ["</g></svg>", ""])
