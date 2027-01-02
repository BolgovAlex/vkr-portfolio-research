"""Длительность и момент первого возврата по агрегированным счетчикам"""


def chart(data):
    navy, teal, blue, grey = "#122f43", "#00756b", "#3657a6", "#485f70"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="t d">',
        '<title id="t">Срок восстановления капитала и потери после входа</title>',
        '<desc id="d">Слева полная длительность ниже вершины и самый длинный участок. Справа причины годового убытка по входам.</desc>',
        '<rect width="1040" height="600" fill="white"/><g font-family="Arial, Helvetica, sans-serif">',
    ]

    def text(x, y, label, size=17, weight=400, fill=navy, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{fill}" font-weight="{weight}">{label}</text>'
        )

    def line(x, y, x2, y2):
        parts.append(f'<path d="M {x} {y} L {x2} {y2}" stroke="#d8e2eb"/>')

    def bar(x, y, width, col, height=32):
        parts.append(
            f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="2" fill="{col}"/>'
        )

    text(32, 45, "Сколько времени заняло восстановление портфеля", 29, 700)
    text(
        32,
        79,
        "США, 31.12.1996 - 28.06.2019. Счета в долях, комиссия 0,03% на сторону. Месячные оценки капитала",
        17,
        400,
        grey,
    )
    text(32, 130, "Ниже прежней вершины", 21, 700)
    text(560, 130, "Ниже уровня входа через год", 21, 700)
    text(32, 161, "Число месяцев из 270", 17, 400, grey)
    text(560, 161, "Число входов из 259", 17, 400, grey)
    bar(32, 185, 16, teal, 16)
    text(56, 199, "Самая длинная серия", 15)
    bar(253, 185, 16, "#c9e6de", 16)
    text(277, 199, "Остальные месяцы", 15)
    bar(560, 185, 16, blue, 16)
    text(584, 199, "Не было возврата", 15)
    bar(752, 185, 16, "#d4def8", 16)
    text(776, 199, "Упал снова после возврата", 15)
    line(532, 106, 532, 458)
    for i, k in enumerate(("H", "M", "B", "E")):
        v = data["books"][k]
        y = 227 + i * 62
        text(32, y + 23, k, 20, 700)
        bar(71, y, v["below"] * 1.72, "#c9e6de")
        bar(71, y, v["longest"] * 1.72, teal)
        text(83, y + 22, v["longest"], 17, 700, "white")
        text(84 + v["below"] * 1.72, y + 22, v["below"], 18, 700)
        g = v["horizons"]["12"]
        bar(560, y, g["end_below"] * 7.2, "#d4def8")
        bar(560, y, g["no_return"] * 7.2, blue)
        text(572, y + 22, g["no_return"], 17, 700, "white")
        text(572 + g["no_return"] * 7.2, y + 22, g["fell_again"], 17, 700, navy)
        text(572 + g["end_below"] * 7.2, y + 22, g["end_below"], 18, 700)
    line(32, 472, 1008, 472)
    text(
        32,
        510,
        "H - исторический Келли, M - Марковиц, B - Келли с бустингом, E - равные веса",
        18,
        700,
    )
    text(
        32,
        542,
        "Первое касание уровня завершает ожидание. Сам месяц возврата не входит в число месяцев ниже вершины",
        17,
        400,
        grey,
    )
    text(
        32,
        571,
        "Годовые отрезки перекрываются. Они описывают один путь каждого портфеля на данных разработки",
        17,
        400,
        grey,
    )
    return "\n".join(parts + ["</g></svg>\n"])
