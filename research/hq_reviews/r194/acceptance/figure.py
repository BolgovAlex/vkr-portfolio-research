"""Разность темпов и относительное отставание на годовых границах"""

from decimal import Decimal as D


def chart(data):
    dark, muted, green, blue, warm = (
        "#112d42",
        "#436174",
        "#006859",
        "#28589a",
        "#963d20",
    )
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="title desc">',
        '<title id="title">Как срок влияет на выбор портфеля</title>',
        '<desc id="desc">Годовые границы 1997-2018. Все 36 отрезков от 15 лет содержат годы с 2004 по 2011. Келли с бустингом лидирует чаще, у исторического Келли меньше худшее отставание.</desc>',
        '<rect width="1000" height="580" fill="#ffffff"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]
    put = out.append

    def text(x, y, label, size=15, color=dark, bold=False, anchor="start"):
        put(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{700 if bold else 400}" font-size="{size}" fill="{color}">{label}</text>'
        )

    def line(x1, y1, x2, y2, c, width=1):
        put(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="{width}" stroke-linecap="round"/>'
        )

    text(
        32,
        32,
        "США    /    1997-2018    /    ИСТОРИЧЕСКИЙ СОСТАВ ИНДЕКСА    /    ДРОБНЫЕ ПОЗИЦИИ",
        14,
        muted,
        True,
    )
    text(32, 72, "У бустинга больше побед и самое большое отставание", 30, dark, True)
    line(32, 93, 968, 93, "#c0d0d8")
    line(543, 112, 543, 450, "#c0d0d8")
    text(32, 129, "Келли H относительно Марковица M", 22, dark, True)
    text(32, 156, "Границы разности средних темпов, лог. б.п. в год", 16, muted)
    left, right, top, bottom = 62, 510, 190, 396
    y = lambda v: round(bottom - (float(v) + 30) * (bottom - top) / 90, 2)
    threshold = D(10000) * D("1.005").ln()
    for v in [-20, 0, 20, 40, 60]:
        line(
            left,
            y(v),
            right,
            y(v),
            "#7e96a6" if not v else "#dfebf0",
            1.5 if not v else 1,
        )
        text(51, y(v) + 5, str(v).replace("-", "−"), 14, muted, False, "end")
    line(left, y(threshold), right, y(threshold), warm, 1.5)
    text(505, y(threshold) - 5, "Ориентир +49,88", 14, warm, True, "end")
    for r in data["lengths"]:
        if r["pair"] != "H-M" or r["years"] < 11:
            continue
        n = r["years"]
        x = 72 + (n - 11) * 39
        c = green if r["positive"] == r["n"] else blue
        y1, y2 = y(r["low_bp"]), y(r["high_bp"])
        line(x, y1, x, y2, c, 5)
        for z in (y1, y2):
            line(x - 6, z, x + 6, z, c, 2)
        text(x, 416, n, 15, c, True, "middle")
    text(
        32, 445, "Срок, лет. Зеленым отмечен перевес H при всех стартах", 14, muted
    )
    text(568, 129, "Что важнее при выборе", 22, dark, True)
    text(568, 156, "Единоличные победы и худшее отставание", 16, muted)
    text(568, 194, "Портфель", 14, muted, True)
    text(811, 194, "Из 253", 14, muted, True, "end")
    text(964, 194, "От лидера", 14, muted, True, "end")
    labels = {
        "H": "Келли, история",
        "B": "Келли, бустинг",
        "M": "Марковиц",
        "E": "Равные доли",
    }
    rows = [r for r in data["regret"] if r["grid"] == "from" and r["years"] == "1"]
    for ix, r in enumerate(rows):
        yy = 230 + ix * 44
        text(568, yy, labels[r["book"]], 17)
        text(
            811,
            yy,
            r["solo"],
            18,
            blue if r["solo"] == max(p["solo"] for p in rows) else dark,
            True,
            "end",
        )
        text(
            964,
            yy,
            f"{100 * D(r['worst']):.2f}%".replace(".", ","),
            18,
            green if r["selected"] else dark,
            True,
            "end",
        )
        line(568, yy + 13, 964, yy + 13, "#dbe6ed")
    text(568, 395, "Еще 10 отрезков закончились ничьей", 16, muted)
    text(568, 423, "Отставание считается от конечного капитала", 15, muted)
    text(568, 444, "лучшей книги на том же отрезке", 15, muted)
    put('<rect x="28" y="469" width="944" height="94" rx="9" fill="#eaf4f1"/>')
    text(
        47,
        497,
        "H выше M на всех 36 отрезках от 15 лет. У всех общие восемь лет, с 2004 по 2011 год",
        18,
        green,
        True,
    )
    text(
        47,
        523,
        "Если вычесть вклад 2009 или отдельно 2011 года, в каждом случае меняется лидер на трех отрезках",
        16,
    )
    text(
        47,
        546,
        "Сравниваем суммы логарифмов при сохраненных решениях. Пересекающиеся отрезки зависимы",
        15,
        muted,
    )
    put("</g></svg>")
    return ("\n".join(out) + "\n").encode()
