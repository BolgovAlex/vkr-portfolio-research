"""Январская траектория и итоговые вклады на двух учебных календарях"""

from html import escape


def money(micro):
    return f"{micro / 1e6:+.2f}".replace(".", ",")


def draw(tables, dest):
    ink = "#112f46"
    muted = "#476276"
    teal = "#006e67"
    blue = "#3458ad"
    gold = "#a94814"
    years = [("2019", teal), ("2021", blue)]
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="610" viewBox="0 0 1160 610" role="img" aria-labelledby="title summary">',
        '<title id="title">Стоимость портфеля Келли за вычетом стоимости портфеля Марковица</title>',
        '<desc id="summary">На обеих учебных сетках при начислении прав в конце января разность увеличилась на 83,25 доллара за счет прав на 333 дополнительные акции. Справа разность разложена по источникам за год.</desc>',
        '<rect width="1160" height="610" fill="#f8fafc"/>',
        '<g font-family="Arial, sans-serif">',
    ]

    def text(x, y, label, size=16, color=ink, bold=400, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{bold}" font-size="{size}" fill="{color}">{escape(str(label))}</text>'
        )

    def line(x1, y1, x2, y2, c="#d1dde5", w=1):
        parts.append(f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{c}" stroke-width="{w}"/>')

    text(36, 38, "ВКР   /   США      УЧЕБНЫЕ ДАННЫЕ      H − M, USD", 15, muted, 700)
    text(36, 82, "Как 333 дополнительные акции повлияли на капитал", 32, ink, 700)
    text(
        36,
        115,
        "Исторический Келли (H) и Марковиц (M) получили один прогноз и начали со 100 000 USD каждый",
        18,
        muted,
    )
    line(36, 141, 1124, 141)
    text(36, 181, "Дневные закрытия января", 21, ink, 700)
    text(632, 181, "Что осталось к концу года", 21, ink, 700)
    line(602, 165, 602, 525)
    for x, (year, color) in zip([36, 325], years, strict=True):
        rows = [
            r
            for r in tables["trace"]
            if r["pair"] == "H-M" and r["year"] == year and r["date"][5:7] == "01"
        ]
        text(x, 217, year, 17, color, 700)

        def Y(v):
            return round(426 - v * 1.63, 2)

        for tick in [-25, 0, 50, 100]:
            text(x + 33, Y(tick) + 5, tick, 14, muted, 400, "end")
            line(x + 42, Y(tick), x + 240, Y(tick), "#859cac" if tick == 0 else "#d7e1e9")
        points = [
            (round(x + 42 + 198 * i / (len(rows) - 1), 2), Y(r["nav_diff_micro"] / 1e6))
            for i, r in enumerate(rows)
        ]
        for idx, (xp, yp) in enumerate(points):
            if idx:
                line(*points[idx - 1], xp, yp, color, 2.6)
            parts.append(
                f'<circle cx="{xp}" cy="{yp}" r="{4 if idx == len(rows) - 1 else 2.6}" fill="{color}"/>'
            )
        text(x + 240, points[-1][1] - 13, money(rows[-1]["nav_diff_micro"]), 16, color, 700, "end")
        text(x + 42, 495, rows[0]["date"][-2:] + ".01", 15, muted)
        text(x + 240, 495, rows[-1]["date"][-2:] + ".01", 15, muted, 400, "end")
    pairs = {r["year"]: r for r in tables["pairs"] if r["pair"] == "H-M"}
    text(632, 222, "Источник разности", 16, muted)
    for x, (year, color) in zip([968, 1116], years, strict=True):
        text(x, 222, year, 17, color, 700, "end")
    for idx, (label, k, sign) in enumerate(
        [
            ("Переоценка акций", "price_move_micro", 1),
            ("Начисленные права", "earned_micro", 1),
            ("Вклад комиссий", "fees_micro", -1),
            ("Итого за год", "nav_micro", 1),
        ]
    ):
        y = 271 + idx * 57
        line(632, y - 32, 1124, y - 32)
        weight = 700 if idx in (1, 3) else 400
        text(632, y, label, 18, ink, weight)
        for x, (year, color) in zip([968, 1116], years, strict=True):
            text(x, y, money(sign * pairs[year][k]), 20, gold if sign < 0 else color, weight, "end")
    text(632, 495, "Итог включает все 252 перехода каждого года", 16, muted)
    parts.append('<rect x="36" y="536" width="1088" height="50" rx="8" fill="#e1eff0"/>')
    text(
        56,
        568,
        "На последнем январском закрытии начислено 333 × 0,25 = 83,25 USD сверх суммы M. Выплата следует позже",
        17,
        ink,
        700,
    )
    dest.write_text("\n".join(parts + ["</g></svg>"]) + "\n", encoding="utf-8")
