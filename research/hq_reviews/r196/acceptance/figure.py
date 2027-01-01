"""Оборот и внешний взнос в одном учебном состоянии"""


def chart(tables):
    row = next(p for p in tables["plans"] if p["key"] == "H/half/caps/100")
    assert row["base"] == "TEST_A × 1" and row["sells"] == "TEST_A × 1, TEST_B × 1"
    rows = [
        ("Без продаж", 0, row["mandatory_deposit"]),
        ("Одна A", row["base_turnover"], row["base_deposit"]),
        ("Одна A и одна B", row["turnover"], 0),
    ]
    paper = "#f5f7fb"
    navy = "#172f47"
    muted = "#476078"
    blue = "#285c9f"
    green = "#006958"

    def usd(m):
        return f"{m // 1_000_000},{m % 1_000_000 // 10000:02d}"

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="title"><title id="title">Три способа защитить лимиты в учебном примере H при движении до одного процента</title><rect width="1000" height="580" fill="#ffffff"/><g font-family="Arial, sans-serif">'
    ]

    def label(x, y, t, size=21, color=navy, bold=400):
        out.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{bold}">{t}</text>'
        )

    label(
        38,
        42,
        "УЧЕБНЫЙ СЧЕТ     /     H     /     ПРОШЛЫЕ ПРОДАЖИ ИСПОЛНЕНЫ ЧАСТИЧНО",
        16,
        muted,
        600,
    )
    label(38, 95, "Как защитить лимиты при изменении цен на ±1%", 34, navy, 700)
    label(
        38,
        133,
        "Взнос поступает заранее. Обязательного выхода из B в этом примере нет",
        22,
        muted,
    )
    label(38, 200, "Продать", 20, muted, 700)
    label(266, 200, "Оборот, USD", 20, blue, 700)
    label(665, 200, "Взнос, USD", 20, green, 700)
    for i, (name, volume, deposit) in enumerate(rows):
        y = 250 + 66 * i
        if i % 2 == 0:
            out.append(
                f'<rect x="22" y="{y - 33}" width="956" height="60" rx="7" fill="{paper}"/>'
            )
        label(38, y + 5, name, 22, navy, 600)
        for x, value, scale, color in [
            (266, volume, 240, blue),
            (665, deposit, 180, green),
        ]:
            maxv = max(z[1 if color == blue else 2] for z in rows)
            width = (value * scale) // maxv
            out.append(
                f'<rect x="{x}" y="{y - 16}" width="{width}" height="28" rx="3" fill="{color}"/>'
            )
            label(x + width + 12, y + 6, usd(value), 22, color, 600)
    label(
        37, 453, "У колонок разные шкалы. Оборот измерен по исходным ценам", 19, muted
    )
    label(
        37,
        502,
        "Если запланированы обе продажи, а одна может сорваться,",
        23,
        navy,
        600,
    )
    label(
        37,
        536,
        "для защиты при любом одном пропуске понадобится "
        + usd(row["deposit_one_miss"])
        + " USD",
        23,
        navy,
        600,
    )
    return ("\n".join(out) + "</g></svg>\n").encode()
