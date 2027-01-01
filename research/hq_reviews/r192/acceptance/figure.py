"""Интервалы среднего роста на общих распределениях рынка и доступа."""

from decimal import Decimal as D


def chart(rows):
    dark, muted, blue, teal, amber = (
        "#102E43",
        "#455F70",
        "#235B99",
        "#006F64",
        "#A14D17",
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name desc">',
        '<title id="name">Где сохраняется выигрыш при отказах</title>',
        '<desc id="desc">Все три относительные разницы между портфелями положительны. В сравнении с деньгами результат H и B отрицателен, интервал K пересекает ноль</desc>',
        '<rect width="1000" height="580" fill="white"/><g font-family="Arial, sans-serif">',
    ]
    put = out.append

    def text(x, y, s, size=16, c=dark, strong=False, align="start"):
        put(
            f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" fill="{c}" font-weight="{700 if strong else 400}">{s}</text>'
        )

    def line(x, y, x2, y2, c, w=1):
        put(f'<path d="M{x} {y}L{x2} {y2}" stroke="{c}" stroke-width="{w}"/>')

    def axis(value):
        return 521 + D(value) * D("0.305")

    text(24, 38, "Прогноз и правило заявки дают разный выигрыш", 28, dark, True)
    text(
        24,
        69,
        "Средняя разность логарифмического роста за год в модели М04, б.п.",
        18,
        muted,
    )
    text(24, 108, "Сравнение", 16, muted, True)
    for x, s in [(875, "Мин."), (971, "Макс.")]:
        text(x, 108, s, 16, muted, True, "end")
    for value in range(-800, 801, 400):
        x = axis(value)
        line(x, 120, x, 447, dark if not value else "#D4E1E9", 2 if not value else 1)
        text(x, 108, value, 15, muted, False, "middle")
    names = (
        "B − H    Прогноз",
        "K − B    Пакет заявок",
        "K − H    Вместе",
        "H − деньги",
        "B − деньги",
        "K − деньги",
    )
    for i, (r, label) in enumerate(zip(rows, names, strict=True)):
        y = 146 + i * 54
        if i == 3:
            line(24, y - 27, 971, y - 27, "#B9CFDA")
        lo, hi = D(r["low"]), D(r["high"])
        c = teal if lo > 0 else blue if hi < 0 else amber
        text(24, y + 6, label, 18, dark, i in (0, 5))
        line(axis(lo), y, axis(hi), y, c, 7)
        for x, v in ((875, lo), (971, hi)):
            put(f'<circle cx="{axis(v)}" cy="{y}" r="6" fill="{c}"/>')
            text(
                x,
                y + 6,
                f"{v:+.2f}".replace(".", ",").replace("-", "−"),
                18,
                c,
                True,
                "end",
            )
    line(24, 463, 971, 463, "#B9CFDA")
    text(
        24,
        491,
        "H и B используют исторический прогноз и бустинг со штатной подачей соответственно",
        17,
    )
    text(
        24,
        519,
        "K сочетает бустинг с выбором пакета по риску. Деньги не приносят дохода",
        17,
    )
    text(
        24,
        552,
        "Отрезок охватывает все допустимые связи рынка с отказами. Фильтр VaR здесь не применяется",
        16,
        muted,
    )
    put("</g></svg>")
    return ("\n".join(out) + "\n").encode()
