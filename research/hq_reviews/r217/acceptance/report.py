"""Частоты по общим календарям. Только разрешенные счетчики"""

from .app import num


def chart(data):
    n = data["calendar"]["n"]
    teal, blue, navy = "#006b64", "#375dac", "#132f40"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title"><title id="title">Число наборов, где у левого счета выше рост или меньше средняя потеря в худших 5 процентах</title><rect width="1040" height="600" fill="#faf9f5"/><g font-family="Arial,sans-serif">'
    ]

    def text(xx, yy, s, size=16, weight=400, color=navy, anchor="start"):
        parts.append(
            f'<text x="{xx:.2f}" y="{yy:.2f}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{s}</text>'
        )

    def line(xx, yy, x2, y2, col="#dce0db", width=1):
        parts.append(
            f'<path d="M {xx:.2f} {yy:.2f} L {x2:.2f} {y2:.2f}" stroke="{col}" stroke-width="{width}"/>'
        )

    text(32, 44, "Рост и годовой риск дают разные ответы", 29, 700)
    text(
        32,
        75,
        "США по июнь 2019 года   /   376 740 наборов по 22 непересекающихся года   /   Комиссия 0,03% на сторону",
        16,
    )
    line(32, 95, 1008, 95)
    text(
        32,
        127,
        "H - исторический Келли  /  B - Келли с бустингом  /  M - Марковиц  /  E - равные веса",
        17,
        600,
    )
    text(32, 175, "Пара", 17, 700)
    text(130, 175, "Слева выше рост", 18, 700, teal)
    text(586, 175, "Слева меньше потери по ES95", 18, 700, blue)
    for i, (pair, p) in enumerate(data["pairs"].items()):
        y = 211 + 40 * i
        text(32, y + 6, pair, 18, 700)
        for a, k, color in (
            (130, p["net"]["positive"], teal),
            (586, p["own"]["negative"], blue),
        ):
            line(a, y, a + 292, y, "#dfe4e1", 13)
            if k:
                line(a, y, a + 292 * k / n, y, color, 13)
            text(a + 397, y + 6, num(k), 17, 700, color, "end")
    line(32, 444, 1008, 444)
    text(32, 478, "Бустинг уступает Марковицу по росту во всех наборах", 20, 700, teal)
    text(
        32,
        510,
        "При этом в 313 258 наборах у бустинга ниже средняя потеря в худших 5% по массе",
        18,
        700,
        blue,
    )
    text(
        32,
        546,
        "Сравнения выполняются на одних и тех же годах. В каждом столбце считаются наборы, а не годы",
        16,
    )
    text(
        32,
        572,
        "В них встречаются лишь 154 из 259 возможных окон. Частоты не дают вероятности будущего результата",
        16,
    )
    return "".join(parts) + "</g></svg>\n"
