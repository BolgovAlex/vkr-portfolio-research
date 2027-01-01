"""Модельные сделки и все длины блоков H против M1."""

from decimal import Decimal as D


def chart(data):
    dark, muted, blue, teal, amber = (
        "#122e47",
        "#466173",
        "#265ca6",
        "#087266",
        "#a54913",
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name desc">',
        '<title id="name">Келли и Марковиц на одном календаре</title>',
        '<desc id="desc">H и M1 имеют близкий объем исполнения при трех совпадающих пакетах. От трех месяцев до двадцати четырех все средние круговых отрезков внутри зоны практического равенства</desc>',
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
        return 277 - D(value) * 16

    def num(value, places=2):
        return f"{D(value):.{places}f}".replace(".", ",").replace("-", "−")

    text(24, 38, "Совпали 3 из 25 пакетов, но 99,53% объема сделок", 28, dark, True)
    text(
        24,
        69,
        "Келли H и Марковиц M1. Счет с 31.03.2017 по 01.04.2019, комиссия 10 б.п.",
        18,
        muted,
    )
    line(24, 89, 976, 89, "#bfced7")
    text(24, 126, "Общий объем с H", 21, dark, True)
    text(24, 154, "Доля по сумме исполнений в USD", 15, muted)
    text(411, 126, "Какие месяцы можно объединять", 21, dark, True)
    text(
        411, 154, "Средняя разность H минус M1, логарифмические б.п. в месяц", 16, muted
    )
    for i, r in enumerate(data["summary"]):
        y = 207 + i * 92
        text(24, y, r["control"], 19, dark, True)
        text(334, y, num(100 * D(r["overlap_ratio"])) + "%", 20, blue, True, "end")
        line(24, y + 21, 334, y + 21, "#e4edf3", 13)
        line(24, y + 21, 24 + D(r["overlap_ratio"]) * 310, y + 21, blue, 13)
        text(24, y + 53, f"Совпало пакетов - {r['same_fills']} из 25", 15, muted)
    line(377, 111, 377, 465, "#cfdae2")
    delta = D(data["summary"][0]["delta_bp"])
    put(
        f'<rect x="477" y="{axis(delta)}" width="490" height="{32 * delta}" fill="#dbf2e9"/>'
    )
    for v in (delta, 0, -delta, -10):
        y = axis(v)
        text(
            468,
            y + 5,
            num(v, 2 if v in (delta, -delta) else 0),
            15,
            muted,
            False,
            "end",
        )
        line(477, y, 967, y, muted if v == 0 else "#acc7ca")
    for row in data["intervals"]:
        if row["control"] != "M1" or row["calendar"] != "circular":
            continue
        i = row["months"]
        x = 472 + 20 * i
        c = teal if row["all_inside"] else amber
        line(x, axis(row["low_bp"]), x, axis(row["high_bp"]), c, 4)
        for k in ("low_bp", "high_bp"):
            put(f'<circle cx="{x}" cy="{axis(row[k])}" r="3" fill="{c}"/>')
        if i in (1, 2, 3, 6, 9, 12, 15, 18, 21, 24):
            text(x, 460, i, 15, muted, False, "middle")
    text(716, 482, "Длина кругового блока, месяцев", 15, muted, False, "middle")
    line(24, 498, 976, 498, "#bfced7")
    text(
        24,
        527,
        "Каждый отрезок справа соединяет минимум и максимум по 24 возможным началам",
        17,
    )
    text(
        24,
        554,
        "С трех месяцев все средние остаются в зеленой области практического равенства S01",
        17,
        teal,
        True,
    )
    put("</g></svg>")
    return ("\n".join(out) + "\n").encode()
