"""Сравнение отдельных побед и одного общего первого места"""

from .app import fmt, Q


def chart(data):
    c = data["cases"]["2020-12-30"]
    p = c["pairs"]
    tau = min(Q(c["orders"][o]["rho_bp"]) for o in ("MHB", "MBH"))
    navy = "#132f40"
    teal = "#006e67"
    rust = "#ba422b"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="600" viewBox="0 0 1040 600" role="img" aria-labelledby="title"><title id="title">Три счета на 30.12.2020. Когда Марковиц может догнать оба портфеля Келли</title><rect width="1040" height="600" fill="#faf9f5"/><g font-family="Arial,sans-serif">'
    ]

    def text(xx, yy, s, size=16, weight=400, color=navy, anchor="start"):
        parts.append(
            f'<text x="{xx:.2f}" y="{yy:.2f}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{s}</text>'
        )

    def line(xx, yy, x2, y2, col="#dce0db", width=1):
        parts.append(
            f'<path d="M {xx:.2f} {yy:.2f} L {x2:.2f} {y2:.2f}" stroke="{col}" stroke-width="{width}"/>'
        )

    def x(v):
        return 312 + (float(v) - 350) * 2.22

    text(32, 44, "Две отдельные победы еще не дают первого места", 28, 700)
    text(
        32,
        77,
        "США, 30.12.2020   /   Целые акции   /   Меняем оценку каждой акции, сохраняя количество и права",
        17,
    )
    line(32, 99, 1008, 99)
    text(
        32,
        136,
        "При каком пределе изменения цены Марковиц догоняет соперников",
        21,
        700,
    )
    text(
        32,
        165,
        "У каждого выпуска своя переоценка, одинаковая для всех счетов. Шкала начинается с 3,5%",
        16,
    )
    for v in range(350, 626, 50):
        line(x(v), 200, x(v), 399, "#dbe1df")
        text(x(v), 422, fmt(Q(v, 100), 1) + "%", 15, 500, navy, "middle")
    for i, (name, limit) in enumerate(
        [
            ("Исторический Келли", p["H-M"]["rho_bp"]),
            ("Келли с бустингом", p["B-M"]["rho_bp"]),
            ("Оба на одних ценах", tau),
        ]
    ):
        limit = Q(limit)
        y = 236 + 66 * i
        color = teal if i != 2 else rust
        text(32, y + 6, name, 18, 700 if i == 2 else 500, color)
        line(x(350), y, x(625), y, "#dde3e1", 5)
        line(x(limit), y, x(625), y, color, 6)
        parts.append(f'<circle cx="{x(limit):.2f}" cy="{y}" r="8" fill="{color}"/>')
        text(1007, y + 6, fmt(limit / 100, 4) + "%", 18, 700, color, "end")
    parts.append(
        f'<path d="M{x(500)} 194 V400" stroke="{navy}" stroke-width="2" stroke-dasharray="6 5"/>'
    )
    text(x(500), 190, "5%", 15, 700, navy, "middle")
    line(32, 446, 1008, 446)
    text(32, 482, "При пределе 5% достижимы четыре строгих порядка из шести", 20, 700)
    text(
        32,
        514,
        "Марковиц может опередить каждого по отдельности. Чтобы догнать обоих, нужен предел",
        17,
    )
    text(
        32,
        540,
        "около "
        + fmt(tau / 100, 4)
        + "%. На самой границе все три оценки капитала совпадают",
        17,
        700,
        rust,
    )
    text(
        32,
        575,
        "Сценарный расчет на сохраненных позициях. Движение реальных цен 31 декабря не восстанавливалось",
        15,
        400,
        "#456171",
    )
    return "".join(parts) + "</g></svg>\n"
