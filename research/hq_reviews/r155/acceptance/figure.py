"""Число дат с гарантией для разных способов соединения полугодий"""

import json
from pathlib import Path


def figure(books):
    colors = ("#17467a", "#00927b", "#f1bd61")
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="565" viewBox="0 0 1120 565" role="img" aria-labelledby="title desc">',
        '<title id="title">Устойчивость годового лимита потери к зависимости полугодий</title>',
        '<desc id="desc">Число дат из 199, когда худший годовой VaR95 укладывается в 25% капитала при разных ограничениях на выбор пар</desc>',
        '<rect width="1120" height="565" fill="#ffffff"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]

    def text(x, y, value, size=21, ink="#1b3047", weight=400, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{ink}" font-weight="{weight}">{value}</text>'
        )

    def rect(x, y, w, h, fill):
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}"/>')

    text(32, 45, "Когда годовой VaR95 не превышает 25% капитала", 32, weight=700)
    text(
        32,
        82,
        "США, 199 дат оценки на каждый счет. Числа внутри полос показывают количество дат",
        21,
    )
    for i, legend in enumerate(
        (
            "Лимит соблюден при любой связи полугодий",
            "Гарантия появляется только после запрета общих месяцев в паре",
            "Даже после запрета возможен выход за лимит",
        )
    ):
        rect(33, 110 + 33 * i, 21, 21, colors[i])
        text(68, 128 + i * 33, legend, 21)
    for i, (k, name) in enumerate(
        (
            ("H", "Келли, история"),
            ("B", "Келли, бустинг"),
            ("M", "Марковиц"),
            ("E", "Равные доли"),
        )
    ):
        a = books[k]
        assert a["n"] == 199 and 0 <= a["all_links"] <= a["all_disjoint"] <= 199
        y = 224 + i * 68
        text(32, y + 33, k, 24, weight=700)
        text(71, y + 33, name, 21)
        x = 272
        for j, count in enumerate(
            (
                a["all_links"],
                a["all_disjoint"] - a["all_links"],
                a["n"] - a["all_disjoint"],
            )
        ):
            if count:
                rect(x, y, 4 * count, 48, colors[j])
                text(
                    x + 2 * count,
                    y + 32,
                    count,
                    21,
                    "#fff" if j < 2 else "#253343",
                    700,
                    "middle",
                )
                x += 4 * count
    text(
        32,
        527,
        "Гарантия действует в модели при заданных распределениях двух полугодий",
        20,
    )
    text(
        32,
        553,
        "Цвет показывает, при каких условиях выполняется ограничение",
        19,
        "#425c72",
    )
    return "\n".join(out + ["</g></svg>"])


if __name__ == "__main__":
    data = json.loads((Path(__file__).parent / "output/joint.json").read_text())
    print(figure(data["books"]))
