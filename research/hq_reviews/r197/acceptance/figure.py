"""Средняя нехватка до цели и смена знака на трех весах доллара"""

from r197.acceptance.app import decimal


def chart(tables):
    row = next(p for p in tables["exact"] if p["key"] == "B-H/1")
    points = [
        (float(v["target"]), float(v["gain"]))
        for v in tables["targets"]
        if 80000 <= float(v["target"]) <= 90000
    ]
    assert points[0][0] == 80000 and points[-1][0] == 90000
    navy = "#172e4a"
    muted = "#445f77"
    blue = "#23539b"
    green = "#006d59"
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="heading"><title id="heading">Чем выше ценность доллара до цели, тем больше влияет единственный год с преимуществом бустинга</title><rect width="1000" height="580" fill="#ffffff"/><g font-family="Arial,sans-serif">'
    ]

    def label(x, y, t, size=19, c=navy, bold=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{c}" font-weight="{bold}">{t}</text>'
        )

    def line(x1, y1, x2, y2, c, weight=1):
        out.append(
            f'<path d="M{x1} {y1}L{x2} {y2}" stroke="{c}" stroke-width="{weight}" />'
        )

    def x(v):
        return 92 + 420 * (v - 80000) / 10000

    def y(v):
        return 282 - 0.8 * v

    label(
        35,
        39,
        "США     /     1997-2018     /     22 ГОДА ПО ОТДЕЛЬНОСТИ     /     100 000 USD В НАЧАЛЕ",
        16,
        muted,
        600,
    )
    label(35, 90, "Когда для владельца выгоднее бустинг", 34, navy, 700)
    label(
        35,
        128,
        "Сравнение с историческим Келли при одинаковой цели на конец года",
        22,
        muted,
    )
    label(35, 176, "Преимущество по дефициту, USD", 21, navy, 600)
    for v in (-200, -100, 0, 100):
        label(79, y(v) + 6, f"{v}", 17, muted, 400, "end")
        line(x(80000), y(v), x(90000), y(v), muted if not v else "#d7e1eb", 1.3)
    for (a, b), (c, d) in zip(points, points[1:]):
        line(x(a), y(b), x(c), y(d), green if b + d > 0 else blue, 4)
    for z in range(80, 91, 2):
        label(x(z * 1000), 469, z, 17, muted, 400, "middle")
    label(305, 498, "Цель, тыс. USD", 18, muted, 500, "middle")
    label(199, 244, "Лучше бустинг", 18, green, 600)
    label(125, 341, "Лучше исторический Келли", 18, blue, 600)
    line(544, 153, 544, 502, "#d7e1eb", 2)
    label(577, 176, "При цели 85 000 USD", 21, navy, 600)
    label(577, 212, "Вес доллара", 17, muted)
    label(577, 234, "до цели", 17, muted)
    label(743, 212, "Разность средних", 17, muted)
    label(743, 234, "полезностей B минус H", 17, muted)
    for i, r in enumerate([1, 12, 13]):
        v = row["mean"] + (r - 1) * row["best_gain"]
        top = 277 + 47 * i
        label(577, top, str(r), 23, navy, 600)
        label(
            743,
            top,
            ("+" if v > 0 else "") + decimal(v),
            23,
            green if v > 0 else blue,
            600,
        )
    line(577, 392, 954, 392, "#d7e1eb", 2)
    label(577, 424, "Граница смены предпочтения", 19, muted)
    label(577, 464, "около " + decimal(row["slope"], 4), 28, navy, 700)
    label(577, 494, "Выше цели вес доллара равен 1", 18, muted)
    label(
        35,
        548,
        "Весь выигрыш по дефициту при этой цели приходится на 2008 год",
        22,
        navy,
        600,
    )
    return ("\n".join(out) + "</g></svg>\n").encode()
