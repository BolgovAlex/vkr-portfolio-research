"""Остаток разницы после последовательного вычета чистых вкладов"""


def chart(z, issues):
    from r208.acceptance.app import money

    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title desc">',
        '<title id="title">Концентрация годовой разницы B минус H</title>',
        '<desc id="desc">Сумма остается положительной после двух вычетов и становится отрицательной после третьего</desc>',
        '<rect width="1040" height="600" fill="white"/>',
        '<g font-family="Arial, sans-serif" fill="#192d46">',
    ]

    def label(x, y, msg, size=17, weight=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}">{msg}</text>'
        )

    label(32, 43, "Насколько разница за год зависит от одной бумаги", 28, 700)
    label(
        32,
        76,
        "Келли с бустингом минус исторический Келли, счет в целых акциях за 2020 год",
        19,
    )
    label(32, 127, "Вычитаемый вклад", 18, 700)
    label(998, 127, "Остаток, USD", 18, 700, "end")
    out.append('<path d="M32 145H1004" stroke="#bccad8"/>')
    for n in (-1000, 0, 1000, 2000, 3000, 4000):
        x = 431 + 0.101 * n
        color = "#617488" if n == 0 else "#e2e8ee"
        out.append(f'<path d="M{x} 155V466" stroke="{color}" stroke-width="1.5"/>')
        label(x, 491, str(n).replace("-", "−"), 16, 400, "middle")
    value = z["net"]
    for i, sec in enumerate([None, *z["removed"].split()]):
        y = 189 + i * 80
        if sec:
            v = issues[sec]["net"]
            value -= v
            label(32, y - 3, sec, 18, 700)
            label(32, y + 21, money(v) + " USD", 17)
        else:
            label(32, y + 6, "Полная разница", 18, 700)
        x = 431 + value / 1e6 * 0.101
        color = "#006e72" if value >= 0 else "#b34627"
        out.append(
            f'<rect x="{min(431, x):.2f}" y="{y - 15}" width="{abs(431 - x):.2f}" height="30" fill="{color}"/>'
        )
        label(998, y + 7, money(value), 21, 700, "end")
    label(
        32,
        538,
        "На каждом шаге вычитается следующий по величине положительный вклад выпуска",
        18,
    )
    label(
        32,
        571,
        "С 12 июня используются сценарные данные. Сделки без этих бумаг не пересчитывались",
        17,
    )
    return "\n".join(out + ["</g></svg>", ""])
