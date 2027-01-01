"""Линии диапазона и три отдельных ответа на известную очередь TEST"""


def chart(summary):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Потеря относительно цели при трех ответах</title>',
        '<desc id="detail">Только M меняет знак между полной и половинной поставкой. При произвольных исполнениях в каждой модели возможны оба знака</desc>',
        '<rect width="1000" height="580" rx="14" fill="#f3f7fa"/>',
        '<g font-family="Arial,sans-serif">',
    ]
    ink, sub, green, blue, orange = (
        "#112f48",
        "#445c72",
        "#006858",
        "#2e56aa",
        "#a24013",
    )

    def label(x, y, t, size=17, color=ink, weight=400, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{color}" font-weight="{weight}">{t}</text>'
        )

    def line(x, y, x2, y2, c, w):
        parts.append(
            f'<path d="M{x} {y} L{x2} {y2}" stroke="{c}" stroke-width="{w}" stroke-linecap="round"/>'
        )

    def axis(amount):
        return 440 + 21 * amount / 1000000

    def number(x):
        return format(x / 1000000, ".3f").replace("-", "−").replace(".", ",")

    label(30, 46, "Одна очередь покупок, разные результаты", 30, ink, 700)
    label(
        30,
        82,
        "Отставание от ценовой цели в USD. Левее нуля счет опережает ориентир",
        19,
        sub,
    )
    cols = [
        ("full", 745, "Все", green),
        ("half", 851, "Половина", blue),
        ("none", 955, "Ничего", orange),
    ]
    for k, x, title, color in cols:
        label(x, 134, title, 17, color, 700, "end")
    for x in (-12, -8, -4, 0, 4, 8):
        at = axis(x * 1000000)
        label(at, 134, str(x).replace("-", "−"), 16, sub, 600, "middle")
        line(at, 147, at, 455, "#8094a6" if x == 0 else "#d2dee7", 2 if x == 0 else 1)
    for i, r in enumerate(summary):
        y = 198 + i * 102
        label(30, y - 4, r["model"], 24, ink, 700)
        label(30, y + 22, ["История", "Бустинг", "Марковиц"][i], 16, sub)
        lo, hi = axis(r["lo"]), axis(r["hi"])
        line(lo, y, hi, y, "#a6bbcd", 9)
        for side in (lo, hi):
            line(side, y - 9, side, y + 9, sub, 2)
        for j, (k, x, title, color) in enumerate(cols):
            cx, cy = axis(r[k]), y + 15 * (j - 1)
            line(cx, cy, cx, y, color, 2)
            parts.append(
                f'<circle cx="{cx}" cy="{cy}" r="7" stroke="white" stroke-width="1.5" fill="{color}"/>'
            )
            label(x, y + 7, number(r[k]), 19, color, 700, "end")
    line(30, 473, 970, 473, "#c4d6e2", 1)
    label(
        30,
        507,
        "Полоса соединяет крайние результаты при всех целых ответах на защищенные покупки",
        17,
    )
    label(
        30,
        536,
        "Продажи исполнены полностью. Половина округлена вниз по каждой бумаге",
        17,
        sub,
    )
    label(
        30,
        562,
        "Вымышленный шаг TEST, 1 000 USD. Цены следующего шага уже известны",
        16,
        sub,
    )
    return "\n".join(parts + ["</g></svg>", ""])
