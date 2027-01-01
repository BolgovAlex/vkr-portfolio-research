"""Пороговые переносы массы на единой шкале для обеих книг."""

from decimal import Decimal as D


def chart(rows):
    dark, muted, blue, teal = "#132E45", "#456073", "#265BA3", "#007263"
    data = {(r["book"], r["criterion"]): r for r in rows}
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name desc">',
        '<title id="name">Где появляется основание вложить деньги</title>',
        '<desc id="desc">Перенос вероятности в процентных пунктах. У обеих книг граница ES ниже границы положительного участия. Для бустинга требуется меньший перенос, чем для исторического Келли</desc>',
        '<rect width="1000" height="580" fill="white"/><g font-family="Arial, sans-serif">',
    ]
    put = out.append

    def text(x, y, s, size=16, c=dark, strong=False, align="start"):
        put(
            f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" fill="{c}" font-weight="{700 if strong else 400}">{s}</text>'
        )

    def line(x, y, x2, y2, c, w=1):
        put(f'<path d="M{x} {y}L{x2} {y2}" stroke="{c}" stroke-width="{w}"/>')

    text(24, 38, "Лимит риска выполнен, а вложение еще невыгодно", 28, dark, True)
    text(
        24,
        69,
        "М04, версия R19. Сколько вероятности нужно перенести к лучшему исходу, п.п.",
        18,
        muted,
    )
    text(24, 105, "Критерий", 16, muted, True)
    text(828, 105, "H", 17, blue, True, "end")
    text(951, 105, "B", 17, teal, True, "end")
    for x, label in ((828, "История"), (951, "Бустинг")):
        text(x, 128, label, 15, muted, False, "end")
    for tick in range(0, 36, 5):
        x = 282 + tick * 12
        line(x, 137, x, 476, "#d7e3eb")
        text(x, 124, tick, 15, muted, False, "middle")
    for i, (label, key, field) in enumerate(
        (
            ("VaR95 до 25%", "marginal", "var_tv"),
            ("ES95 до 25%", "marginal", "es_tv"),
            ("Выгодна ненулевая доля", "marginal", "joint_tv"),
            ("Выгодна полная доля", "full_log", "joint_tv"),
            ("Полная доля оптимальна", "full_optimum", "joint_tv"),
        )
    ):
        y = 168 + i * 69
        if i == 2:
            line(24, y - 36, 956, y - 36, "#aac0cd", 2)
        text(24, y + 6, label, 18, dark, i == 2)
        for book, color, dy, tx in (("H", blue, -9, 828), ("B", teal, 9, 951)):
            row = data[book, key]
            value = 100 * D(row[field])
            x = 282 + 12 * value
            closed = i < 2 or row["attained"]
            line(282, y + dy, x, y + dy, color, 4)
            fill = color if closed else "white"
            put(
                f'<circle cx="{x}" cy="{y + dy}" r="5.5" stroke="{color}" stroke-width="2.5" fill="{fill}"/>'
            )
            text(
                tx,
                y + 6,
                ("≥ " if closed else "> ") + f"{value:.2f}".replace(".", ","),
                19,
                color,
                True,
                "end",
            )
    line(24, 488, 955, 488, "#aac0cd")
    text(
        24,
        518,
        "Открытая точка означает строгое превышение порога, закрашенная включает равенство",
        17,
    )
    text(
        24,
        548,
        "Пороги округлены. Перенос служит проверкой чувствительности, исходные веса сохранены",
        16,
        muted,
    )
    put("</g></svg>")
    return ("\n".join(out) + "\n").encode()
