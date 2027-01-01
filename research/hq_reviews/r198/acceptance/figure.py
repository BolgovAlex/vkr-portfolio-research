"""Границы смены знака в учебном примере"""


def chart(tables):
    rows = {r["key"][0]: r for r in tables["summary"] if r["key"].endswith("/full")}
    navy = "#172f48"
    muted = "#445d75"
    colors = ("#64768c", "#25579e", "#006d5b")
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="heading"><title id="heading">Минимальное число неполученных акций для смены знака результата при фиксированных продажах</title><rect width="1000" height="580" fill="#ffffff"/><g font-family="Arial,sans-serif">'
    ]

    def label(x, y, t, size=19, c=navy, bold=400):
        parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{c}" font-weight="{bold}">{t}</text>'
        )

    def block(x, y, w, h, c):
        parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="{c}"/>'
        )

    label(
        35,
        38,
        "УЧЕБНЫЙ СЧЕТ     /     ПРОДАЖИ ИСПОЛНЕНЫ ПОЛНОСТЬЮ     /     ШАГ 72",
        16,
        muted,
        600,
    )
    label(
        35, 84, "Сколько акций надо недокупить, чтобы обойти удержание", 30, navy, 700
    )
    label(
        35,
        120,
        "Минимум по каждому условию, в штуках. Купленные бумаги оценены по ценам закрытия",
        20,
        muted,
    )
    for x, n, c in zip(
        (35, 251, 490),
        ("Только знак", "Оба лимита", "Лимиты и выход из неактивных"),
        colors,
    ):
        block(x, 151, 16, 16, c)
        label(x + 26, 166, n, 19, c, 600)
    for i, (name, model) in enumerate(
        (("Бустинг", "B"), ("Исторический Келли", "H"), ("Марковиц", "M"))
    ):
        y = 207 + i * 104
        label(35, y + 42, name, 20, navy, 600)
        for j, k in enumerate(("flip", "caps", "exit")):
            n = rows[model][k]
            assert n is not None
            block(265, y + j * 25, 45 * n, 19, colors[j])
            label(275 + 45 * n, y + j * 25 + 16, n, 20, colors[j], 700)
    label(
        35,
        535,
        "Удержание само нарушает лимит на выпуск. Все сравнения выполнены после закрытия",
        19,
        navy,
        500,
    )
    label(
        35,
        563,
        "Перенос этих решений на момент подачи потребовал бы знания будущих цен",
        18,
        muted,
    )
    return ("\n".join(parts) + "</g></svg>\n").encode()
