"""Доля исходного номинала, которую могли недополучить"""


def chart(summary):
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title desc">',
        '<title id="title">Недобор по разным размерам заявки</title>',
        '<desc id="desc">У AMZN самый большой недобор при 2 000 акций и при 100 000 USD. На 10 000 USD границы пересекаются</desc>',
        '<rect width="1040" height="600" fill="white"/>',
        '<g font-family="Arial, sans-serif" fill="#192d46">',
    ]

    def label(x, y, msg, size=17, weight=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}">{msg}</text>'
        )

    label(27, 41, "Какая часть заявки могла остаться без исполнения", 28, 700)
    label(
        28, 74, "Доля в сумме номиналов по 24 сигналам каждой бумаги, в процентах", 19
    )
    for i in range(0, 81, 20):
        x = 296 + 6 * i
        label(x, 115, str(i), 16, 400, "middle")
        out.append(f'<path d="M{x} 128V487" stroke="#d3dce6" />')
    label(898, 115, "Недобор, %", 16, 700, "middle")
    for j, (mode, title) in enumerate(
        [
            ("Q2000", "2 000 акций"),
            ("USD100000", "100 000 USD"),
            ("USD10000", "10 000 USD"),
        ]
    ):
        y = 150 + j * 125
        label(27, y + 39, title, 19, 700)
        for i, row in enumerate(r for r in summary if r["mode"] == mode):
            cy = y + i * 34
            color = "#006e72" if i == 0 else "#425d83"
            label(186, cy + 6, row["symbol"], 17, 700)
            a, b = [
                296 + 600 * row[k] / row["nominal2"] for k in ("short_lo2", "short_hi2")
            ]
            out.append(
                f'<path d="M{a:.4f} {cy}H{b:.4f}" stroke="{color}" stroke-width="8" stroke-linecap="round"/>'
            )
            for pos in sorted({a, b}):
                out.append(f'<circle cx="{pos:.4f}" cy="{cy}" r="5.5" fill="{color}"/>')
            v = row["low_pct"]
            if a != b:
                v += " - " + row["high_pct"]
            label(898, cy + 6, v.replace(".", ","), 18, 700 if not i else 400, "middle")
        if j < 2:
            out.append(f'<path d="M26 {y + 96}H1006" stroke="#d3dce6"/>')
    label(
        28,
        526,
        "Отрезок показывает границы по снимкам, точка - совпадение обеих границ",
        18,
    )
    label(
        28,
        558,
        "Nasdaq, 21.06.2012. Для каждого заказа взят худший объем при задержках 0, 100 и 1 000 мс",
        16,
    )
    label(
        28,
        582,
        "Расчет по середине котировок сигнала, без дополнительного ограничения кассы",
        16,
    )
    return "\n".join(out + ["</g></svg>", ""])
