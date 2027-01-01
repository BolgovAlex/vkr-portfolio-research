"""Как меняется оценка одной заявки при двух лимитах"""


def chart(summary):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Переоценка исполненной и оставшейся части</title><desc id="detail">Потери при двух заранее заданных лимитах на одну заявку за одну сессию</desc>',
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

    t = summary[0]
    red = "#ac442c"
    text(32, 45, "Потеря на весь заказ через полчаса", 31, navy, 700)
    text(
        32,
        78,
        "Nasdaq, 21 июня 2012 года   /   AMZN, INTC, MSFT   /   3 б.п. комиссии",
        18,
        muted,
    )
    text(
        32,
        127,
        f"В {t['base_fail']} из {t['n']} срезов потеря при исходном лимите выше 0,1%",
        23,
        navy,
        700,
    )
    text(32, 159, "Что стало с этими срезами при лимите из ценового бюджета", 17, muted)
    x = 32
    for label, value, color in [
        ("В пределах 0,1%", t["rescued"], green),
        ("Неясно", t["status_unknown"], blue),
        ("Выше 0,1%", t["status_fail"], red),
    ]:
        size = 936 * value / t["base_fail"]
        box(x, 180, size, 65, color)
        text(x + size / 2, 220, f"{label}    {value}", 20, "white", 700, "middle")
        x += size
    box(32, 279, 936, 1, pale)
    text(32, 320, "Как изменился результат при всех трех задержках", 23, navy, 700)
    text(
        32,
        351,
        f"{t['tasks']} задач   /   Одна задача объединяет 0, 100 и 1 000 мс",
        17,
        muted,
    )
    for i, (label, key, color) in enumerate(
        [
            ("Строго лучше", "win", green),
            ("Строго хуже", "loss", red),
            ("Одинаково", "equal", navy),
            ("Прочие исходы", "other", blue),
        ]
    ):
        a = 32 + 238 * i
        box(a, 376, 221, 94, "white")
        box(a, 376, 221, 4, color)
        text(a + 16, 423, t["order_" + key], 32, color, 700)
        text(a + 16, 452, label, 17, muted)
    text(
        32,
        516,
        "Лимит ограничивает цену исполненных акций. Остаток оценивается по новой середине котировок",
        17,
        navy,
    )
    text(
        32,
        546,
        "Срезы зависимы. У последних 72 нет следующей отметки, они исключены из сравнения",
        16,
        muted,
    )
    return "\n".join(parts + ["</g></svg>", ""])
