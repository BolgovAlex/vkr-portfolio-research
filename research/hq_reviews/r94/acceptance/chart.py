"""Входы рисунка - девять наблюдений из годовой таблицы"""

from decimal import Decimal as D
from html import escape


def draw(rows, dest):
    dark = "#102e43"
    gray = "#455e6e"
    teal = "#00695e"
    blue = "#23569b"
    orange = "#a14920"
    colors = {"H": teal, "B": blue, "M": orange}
    panels = [
        (227, "Доходность", "выше лучше", "return_pct", D(20)),
        (542, "Макс. просадка", "ниже лучше", "dd_pct", D(12)),
        (858, "Номинал к старту", "ниже лучше", "turnover_pct", D(1000)),
    ]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="712" viewBox="0 0 1160 712" role="img" aria-labelledby="headline desc">',
        '<title id="headline">Три стратегии, три отдельных годовых старта США</title>',
        '<desc id="desc">В 2020 году у бустинга наибольшая доходность и наименьшая просадка, но наибольшая сумма покупок и продаж. В 2021 году исторический Келли обошел обе альтернативы по всем трем критериям.</desc>',
        '<rect width="1160" height="712" fill="white"/>',
        '<g font-family="Arial, sans-serif">',
    ]

    def text(x, y, label, size=16, c=dark, bold=400, anchor="start"):
        svg.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{c}" font-weight="{bold}">{escape(label)}</text>'
        )

    def rect(x, y, w, h, fill, r=0):
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"/>')

    text(32, 34, "США    /    ТРИ ОТДЕЛЬНЫХ ГОДОВЫХ СТАРТА    /    АРХИВНАЯ МОДЕЛЬ", 15, gray, 700)
    text(32, 76, "В 2020 году бустинг выиграл по росту и просадке, но торговал больше", 29, dark, 700)
    for start, m, title in [
        (32, "H", "Исторический Келли"),
        (352, "B", "Келли с бустингом"),
        (670, "M", "Марковиц"),
    ]:
        rect(start, 101, 22, 22, colors[m], 4)
        text(start + 11, 118, m, 16, "#ffffff", 700, "middle")
        text(start + 31, 118, title, 17)
    text(1123, 118, "Старт 100 000 USD", 16, gray, 400, "end")
    for x, label, desc, _, scale in panels:
        text(x, 164, label + ", %", 19, dark, 700)
        text(x, 188, f"Шкала от 0 до {scale}%, {desc}", 14, gray)
    for idx, year in enumerate(("2019", "2020", "2021")):
        data = {r["model"]: r for r in rows if r["year"] == year}
        y = 207 + idx * 132
        rect(24, y, 1112, 122, "#edf3fc" if year == "2020" else "#f5f8fa", 10)
        text(45, y + 68, year, 25, dark, 700)
        for i, m in enumerate("HBM"):
            yy = y + 26 + i * 35
            text(171, yy + 6, m, 18, colors[m], 700)
            for x, _, _, key, scale in panels:
                v = data[m][key]
                v = D(v)
                assert 0 <= v <= scale
                rect(x, yy - 7, 177, 14, "#dbe3eb", 3)
                rect(x, yy - 7, f"{v / scale * 177:.2f}", 14, colors[m], 3)
                text(x + 255, yy + 6, f"{v:.2f}".replace(".", ","), 17, dark, 700, "end")
    text(
        32,
        637,
        "Доходность за год после учтенной комиссии. Просадка измерена от пика по дневным закрытиям",
        17,
    )
    text(
        32,
        665,
        "Номинал включает обе стороны записанных исполнений. У 25 из 1 412 подач нет записи исполнения",
        16,
        gray,
    )
    text(
        32,
        689,
        "Показатели относятся к данным разработки. Состав и капитал на старте каждого года заданы заново",
        16,
        gray,
    )
    dest.write_text("\n".join(svg + ["</g></svg>"]) + "\n", encoding="utf-8")
