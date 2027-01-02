"""Три разных порога на одной шкале базисных пунктов"""

from fractions import Fraction


def chart(row, cash):
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title desc">',
        '<title id="title">Три порога ухудшения цены, сравнение B и H</title>',
        '<desc id="desc">Резерв покупок B может оказаться недостаточным раньше, чем исчезнет преимущество по капиталу</desc>',
        '<rect width="1040" height="600" fill="white"/>',
        '<g font-family="Arial, sans-serif" fill="#192d46">',
    ]

    def label(x, y, msg, size=17, weight=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}">{msg}</text>'
        )

    label(32, 44, "При каком отклонении цены теряется гарантия", 28, 700)
    label(32, 78, "Келли с бустингом (B) против исторического Келли (H), 2020 год", 20)
    label(32, 124, "Первый допустимый случай", 17, 700)
    label(935, 124, "Порог", 17, 700, "middle")
    for n in (0, 100, 200, 300, 400):
        x = 368 + 1.15 * n
        out.append(f'<path d="M{x} 146V438" stroke="#d3dce6" />')
        label(x, 462, str(n), 16, 400, "middle")
    for i, (name, detail, value, color) in enumerate(
        (
            (
                "Нехватка денег у B",
                "для одной из следующих подач",
                cash["B"]["threshold_bp"],
                "#b34627",
            ),
            (
                "Потеря преимущества B",
                "только ценовые ограничения",
                row["price_bp"],
                "#425d83",
            ),
            (
                "Потеря преимущества B",
                "с деньгами на все подачи",
                row["upper_bp"],
                "#006e72",
            ),
        )
    ):
        y = 189 + i * 100
        label(32, y - 4, name, 19, 700)
        label(32, y + 22, detail, 17)
        rate = float(Fraction(value))
        x = 368 + 1.15 * rate
        out.append(
            f'<path d="M368 {y}H{x:.3f}" stroke="{color}" stroke-width="8"/><circle cx="{x:.3f}" cy="{y}" r="8" fill="{color}"/>'
        )
        label(935, y - 2, (f"{rate:.2f} б.п.").replace(".", ",", 1), 19, 700, "middle")
        label(935, y + 21, f"{rate / 100:.4f}%".replace(".", ","), 16, 400, "middle")
    label(598, 492, "Базисные пункты от цены сделки", 16, 400, "middle")
    label(
        32,
        537,
        "Три порога получены на разных наборах цен. Количества, даты и лимиты сохранены",
        18,
    )
    label(
        32,
        571,
        "С 12 июня используются сценарные данные. После сигнала 30 ноября новых подач в расчете нет",
        17,
    )
    return "\n".join(out + ["</g></svg>", ""])
