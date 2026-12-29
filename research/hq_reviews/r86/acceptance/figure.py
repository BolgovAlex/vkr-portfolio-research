"""Средняя абсолютная ошибка по одним и тем же ценам в каждой строке."""

import csv
import sys
from pathlib import Path


def chart(folder):
    with (folder / "common.csv").open() as f:
        grid = {(x["year"], x["group"], x["method"]): x for x in csv.DictReader(f) if x["sample"] == "PAIR"}
    blue, orange, ink = "#175992", "#ad490e", "#153347"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="588" viewBox="0 0 1160 588" role="img">',
        "<title>Ошибка оценки закрытия на всей выборке и у выпусков с дивидендом</title>",
        '<rect width="1160" height="588" fill="#ffffff"/>',
        '<g font-family="Arial, sans-serif">',
    ]

    def label(x, y, t, size=21, color=ink, weight=400, align="start"):
        svg.append(
            f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" fill="{color}" font-weight="{weight}">{t}</text>'
        )

    def line(x, y, r, z, c, w):
        svg.append(f'<path d="M{x} {y} L{r} {z}" stroke="{c}" stroke-width="{w}"/>')

    label(35, 47, "Помогает ли движение других акций оценить закрытие?", 31, weight=700)
    label(35, 85, "Средняя абсолютная ошибка в б.п. от скрытой цены, меньше - точнее", 21, "#385567")
    for x, c, t in [(45, blue, "С учетом других акций"), (375, orange, "Предыдущая цена")]:
        svg.append(f'<circle cx="{x}" cy="128" r="8" fill="{c}"/>')
        label(x + 20, 135, t, 20)
    label(1073, 133, "Выигрыш, б.п.", 19, weight=700, align="middle")
    for b in range(50, 131, 10):
        x = 337 + (b - 50) * 8
        line(x, 184, x, 501, "#d7e1e7", 1)
        label(x, 170, b, 17, "#48606c", align="middle")
    line(35, 341, 1128, 341, "#a5bac4", 1)
    for i, (group, year) in enumerate(
        [("ALL", "2019"), ("ALL", "2021"), ("EVENT", "2019"), ("EVENT", "2021")]
    ):
        a, b = [grid[year, group, k] for k in ("PEERS", "PREV")]
        y = [220, 297, 389, 468][i]
        e, f = [float(r["mae_bp"]) for r in (a, b)]
        left, right = [round(337 + (v - 50) * 8, 3) for v in (e, f)]
        label(35, y + 7, year + "  " + ("Все" if group == "ALL" else "Дивиденд"), 20, weight=700)
        label(288, y + 7, f"n = {int(a['n']):,}".replace(",", " "), 17, "#48606c", align="end")
        line(left, y, right, y, "#96acb7", 5)
        for x, v, c in [(left, e, blue), (right, f, orange)]:
            if x == left:
                svg.append(f'<circle cx="{x}" cy="{y}" r="8" fill="{c}"/>')
            else:
                svg.append(f'<rect x="{x - 8}" y="{y - 8}" width="16" height="16" fill="{c}"/>')
            at_left = x == min(left, right)
            label(
                round(x + (-14 if at_left else 14), 3),
                y + 7,
                f"{v:.2f}".replace(".", ","),
                19,
                c,
                700,
                "end" if at_left else "start",
            )
        label(1073, y + 7, f"{f - e:+.2f}".replace(".", ","), 23, blue if f > e else orange, 700, "middle")
    label(
        35,
        540,
        "У самих бумаг с дивидендом ошибка выросла на 3,83 б.п. в 2019 и снизилась на 22,47 б.п. в 2021",
        20,
        weight=700,
    )
    label(
        35, 569, "Данные разработки США. В каждой проверке скрыта цена только одного выпуска", 18, "#48606c"
    )
    svg.extend(["</g>", "</svg>"])
    (folder / "comparison.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")


if __name__ == "__main__":
    chart(Path(sys.argv[1]))
