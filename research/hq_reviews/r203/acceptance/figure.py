"""Знак потери до и после учета недобора"""


def chart(summary):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="580" viewBox="0 0 1000 580" role="img" aria-labelledby="name detail">',
        '<title id="name">Смена знака потери по пяти решениям</title><desc id="detail">До и после учета сокращения покупок на двух сигналах</desc>',
        '<rect width="1000" height="580" rx="14" fill="#f5f8fa"/>',
        '<g font-family="Arial,sans-serif">',
    ]
    navy = "#133049"
    muted = "#40566c"
    green = "#04786c"
    blue = "#335d92"
    pale = "#d7e0e6"
    amber = "#e6ac39"

    def text(a, b, s, size=17, c=navy, bold=400, anchor="start"):
        parts.append(
            f'<text x="{a}" y="{b}" font-size="{size}" fill="{c}" text-anchor="{anchor}" font-weight="{bold}">{s}</text>'
        )

    def box(a, b, w, h, c):
        if w:
            parts.append(f'<rect x="{a}" y="{b}" width="{w}" height="{h}" fill="{c}"/>')

    from fractions import Fraction

    selected = sorted(
        (r for r in summary if r["reversal"] == "YES"),
        key=lambda x: x["id"][2:] + x["id"][0],
    )
    red = "#ac442c"
    text(32, 46, "Сокращение заявок изменило знак потери", 32, navy, 700)
    text(
        32,
        81,
        "5 из 36 решений   /   США, 2020 год   /   в б.п. от капитала на сигнале",
        18,
        muted,
    )
    text(32, 132, "Сигнал", 16, muted, 700)
    text(175, 132, "Книга", 16, muted, 700)
    text(690, 132, "Сделки", 16, muted, 700, "end")
    text(818, 132, "Сокращение", 16, muted, 700, "end")
    text(960, 132, "Весь пакет", 16, muted, 700, "end")
    box(32, 144, 936, 1, pale)
    for i, r in enumerate(selected):
        y = 178 + i * 55
        if i == 2:
            box(32, y - 28, 936, 1, pale)
        text(
            32, y + 6, "31.01.2020" if r["phase"] == "MODEL" else "30.06.2020", 18, navy
        )
        text(203, y + 6, r["id"][0], 18, navy, 700, "middle")
        box(507, y - 19, 1, 38, muted)
        for key, x in (("execution_bp", 690), ("cut_bp", 818), ("total_bp", 960)):
            val = float(Fraction(r[key]))
            color = red if val > 0 else green
            text(
                x,
                y + 6,
                f"{val:+.2f}".replace(".", ","),
                19,
                color,
                700 if x == 960 else 400,
                "end",
            )
            width = val * 1.5
            if key == "total_bp":
                box(min(507, 507 + width), y - 6, abs(width), 12, color)
    box(32, 434, 936, 1, pale)
    text(
        32,
        469,
        "Полосы показывают весь пакет. Плюс означает отставание, минус - выигрыш против ориентира",
        17,
        navy,
    )
    text(
        32,
        500,
        "В январе снятые покупки помогли, в июне помешали. Вклад отказов для этих пяти решений нулевой",
        17,
        navy,
    )
    text(
        32,
        546,
        "H - исторический Келли, B - бустинг, M - Марковиц. Июньские результаты зависят от сценарных цен",
        16,
        muted,
    )
    return "\n".join(parts + ["</g></svg>", ""])
