"""Частота меньших потерь и сравнение по среднему ES95"""

from .app import select


def chart(data):
    navy, teal, blue, grey = "#122f43", "#00756b", "#3657a6", "#485f70"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="t d">',
        '<title id="t">Частота меньшего ES95 и сравнение средних потерь</title>',
        '<desc id="d">Две схемы дают разное большинство для бустинга и Марковица при равной кратности всех окон. Цвета обозначают схемы.</desc>',
        '<rect width="1040" height="600" fill="#ffffff"/><g font-family="Arial, Helvetica, sans-serif">',
    ]

    def text(x, y, label, size=17, weight=400, fill=navy, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{fill}" font-weight="{weight}">{label}</text>'
        )

    def line(x, y, x2, y2, stroke="#d8e2eb", extra=""):
        parts.append(f'<path d="M {x} {y} L {x2} {y2}" stroke="{stroke}" {extra}/>')

    text(32, 45, "Кто чаще выигрывает и у кого меньше потери", 30, 700)
    text(
        32,
        79,
        "В каждом наборе 21 непересекающийся год. Все 259 окон получают одинаковый вес внутри схемы",
        17,
        400,
        grey,
    )
    text(32, 129, "Пара", 17, 700)
    text(177, 129, "Доля наборов с меньшим ES95 левого счета", 17, 700)
    text(734, 112, "У кого меньше ES95", 17, 700)
    text(734, 137, "В среднем", 16, 400, grey)
    text(867, 137, "По 259 окнам", 16, 400, grey)
    line(32, 150, 1008, 150)
    for x, label in [(177, "0%"), (378, "50%"), (579, "100%")]:
        text(x, 176, label, 14, 400, grey, "middle")
        line(x, 184, x, 426, grey if x == 378 else "#e1e9ee", 'stroke-dasharray="4,4"')
    for i, pair in enumerate(("B-M", "H-M")):
        v = select(data, pair)
        l, r = pair.split("-")
        base = 216 + 133 * i
        text(32, base + 30, f"{l} и {r}", 21, 700)
        for j, row in enumerate(v["rows"]):
            y = base + 54 * j
            col = (teal, blue)[j]
            n = row["n"]
            k = row["lower_es"]
            ratio = k / n
            text(110, y + 5, row["scheme"], 14, 700, col)
            parts.append(
                f'<rect x="177" y="{y - 15}" width="{402 * ratio:.2f}" height="30" rx="3" fill="{col}"/>'
            )
            text(189, y + 6, f"{100 * ratio:.1f}%".replace(".", ","), 17, 700, "#fff")
            text(600, y + 5, f"{k} из {n}", 17, 400, navy)
            for x, metric in [(778, "mean_es_sign"), (922, "pooled_es_sign")]:
                text(
                    x,
                    y + 6,
                    {-1: l, 1: r, 0: "близки"}[row[metric]],
                    20,
                    700,
                    navy,
                    "middle",
                )
    line(32, 308, 1008, 308)
    line(32, 444, 1008, 444)
    text(
        32,
        478,
        "B - Келли с бустингом, H - исторический Келли, M - календарный Марковиц",
        18,
        700,
    )
    text(
        32,
        510,
        "Между началами лет в EVEN проходит 12 или 13 месяцев, в RUN - 12 или 19. ES95 учитывает худшие 5%",
        17,
        400,
        grey,
    )
    text(
        32,
        540,
        "Черта 50% показывает границу большинства. Наборы используют одну историю США на этапе разработки",
        17,
        400,
        grey,
    )
    text(32, 570, "Частота не дает вероятности выигрыша в будущем", 17, 400, grey)
    return "\n".join(parts + ["</g></svg>\n"])
