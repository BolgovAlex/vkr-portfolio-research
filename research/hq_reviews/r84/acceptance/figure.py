"""Динамика капитала и разложение разности H и B по данным сборки R84"""

import csv
from decimal import Decimal
from html import escape
from pathlib import Path


def money(micro):
    return f"{Decimal(micro) / 1000000:+,.3f}".replace(",", " ").replace(".", ",").replace("-", "−")


def draw(folder):
    with (folder / "daily.csv").open(newline="", encoding="utf-8") as file:
        data = [row for row in csv.DictReader(file) if row["year"] == "2019"]
    paths = {m: [r for r in data if r["model"] == m] for m in "HBM"}
    start = 100_000_000_000
    nav = {m: [start] + [int(r["nav_micro"]) for r in path] for m, path in paths.items()}
    if nav["H"] != nav["M"] or {len(p) for p in nav.values()} != {253}:
        raise ValueError("изменились состав или длина рядов")

    def difference(key):
        return sum(int(a[key]) - int(b[key]) for a, b in zip(paths["H"], paths["B"], strict=True))

    earned = difference("earned_micro")
    costs = -difference("fees_micro")
    net = nav["H"][-1] - nav["B"][-1]
    if earned + costs != net:
        raise ValueError("не сходится разность стоимости")
    ink = "#182d43"
    gray = "#455c73"
    teal = "#006e67"
    red = "#ac411e"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="536" viewBox="0 0 1160 536" role="img" aria-labelledby="title description">',
        '<title id="title">Стоимость учебных счетов при неизменной цене акций</title>',
        f'<desc id="description">Учебный календарь США 2019 года. Значения H и M совпадают на каждом закрытии. Разность H и B в конце года {money(net)} USD</desc>',
        '<rect width="1160" height="536" fill="white"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]

    def label(x, y, value, size=17, fill=ink, weight=400, anchor="start"):
        svg.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{weight}" font-size="{size}" fill="{fill}">{escape(value)}</text>'
        )

    def line(x1, y1, x2, y2, color="#d8e0e7", size=1):
        svg.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{size}"/>'
        )

    label(32, 43, "Стоимость портфелей при постоянной цене акций", 29, ink, 700)
    label(
        32,
        76,
        "Учебный календарь США 2019 года, 252 закрытия. Начальный капитал каждого счета 100 000 USD",
        18,
        gray,
    )
    label(32, 125, "Изменение с начала года, USD", 19, ink, 700)
    for x, name, color in ((446, "H и M", teal), (593, "B", red)):
        line(x, 119, x + 29, 119, color, 4)
        label(x + 39, 125, name, 18, color, 700)

    def x(i):
        return round(95 + 623 * i / 252, 2)

    def y(micro):
        return round(414 - 264 * micro / 4_500_000_000, 2)

    for v in range(0, 4001, 1000):
        pos = y(v * 1_000_000)
        line(95, pos, 718, pos, "#8092a4" if v == 0 else "#dfe6ed")
        label(82, pos + 6, f"{v:,}".replace(",", " "), 16, gray, 400, "end")
    for i, month in enumerate(
        ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"], 1
    ):
        indices = [j for j, r in enumerate(paths["H"], 1) if int(r["date"][5:7]) == i]
        label(x((min(indices) + max(indices)) / 2), 456, month, 15, gray, 400, "middle")
    for m, color in (("H", teal), ("B", red)):
        d = f"M{x(0)} {y(0)}"
        for i, v in enumerate(nav[m][1:], 1):
            if v != nav[m][i - 1]:
                d += f"H{x(i)}V{y(v - start)}"
        d += f"H{x(252)}"
        svg.append(
            f'<path d="{d}" stroke="{color}" fill="none" stroke-width="3.5" stroke-linejoin="round"/>'
        )
        svg.append(f'<circle cx="{x(252)}" cy="{y(nav[m][-1] - start)}" r="5" fill="{color}"/>')
    line(752, 109, 752, 463)
    label(782, 125, "Разность H и B, USD", 19, ink, 700)
    for pos, name, value, color in (
        (175, "Дополнительные начисления", earned, teal),
        (268, "Дополнительные комиссии H", costs, red),
        (385, "Разность на 31 декабря", net, ink),
    ):
        label(782, pos, name, 18, gray)
        label(782, pos + 42, money(value), 31, color, 700)
    line(782, 342, 1127, 342)
    line(32, 481, 1128, 481)
    label(
        32,
        513,
        "Права учтены в день начисления. Перевод суммы из требований в кассу не меняет стоимость счета",
        17,
        gray,
    )
    svg.extend(["</g>", "</svg>"])
    (folder / "capital.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")


if __name__ == "__main__":
    draw(Path(__file__).parent / "output")
