"""Вклад позиций в переоценку без выбора дат по рыночным результатам"""

from decimal import Decimal
from html import escape


def draw(tables, file):
    # Один и тот же критерий выбора примера для обоих календарей
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="624" viewBox="0 0 1160 624" role="img" aria-labelledby="title info">',
        '<title id="title">Встречные изменения цен в учебном портфеле H</title>',
        '<desc id="info">В двух примерах крупные положительные и отрицательные вклады дают суммарное изменение менее 15 центов</desc>',
        '<rect width="1160" height="624" fill="#ffffff"/>',
        '<g font-family="Arial, sans-serif" fill="#172f40">',
    ]

    def label(x, y, text, size=18, bold=400, color="#172f40", anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{bold}" fill="{color}">{escape(str(text))}</text>'
        )

    def line(x, y, end, height):
        out.append(f'<path d="M{x},{y}H{end}V{height}" fill="none" stroke="#bccbd3"/>')

    def money(amount):
        return f"{Decimal(amount) / 1_000_000:+.2f}".replace(".", ",").replace("-", "−")

    label(36, 38, "ВКР   /   США      R92      УЧЕБНЫЕ ЦЕНЫ", 15, 700, "#217672")
    label(36, 87, "Почему итог по счету скрывает движение отдельных бумаг", 33, 700)
    label(
        36,
        121,
        "Переоценка входящих позиций H за одну сессию, USD. Одинаковая шкала в обоих примерах",
        20,
        400,
        "#495f70",
    )
    for idx, year in enumerate(("2019", "2021")):
        selected = max(
            (r for r in tables["daily"] if r["year"] == year and r["model"] == "H"),
            key=lambda r: r["cancellation_micro"],
        )
        date = selected["date"]
        items = [
            r for r in tables["positions"] if r["year"] == year and r["model"] == "H" and r["date"] == date
        ]
        assert len(items) == 4
        x = 36 + idx * 562
        origin = x + 263
        label(x, 179, ".".join(date.split("-")[::-1]), 23, 700)
        label(x + 510, 179, "Вклад, USD", 16, 400, "#51677a", "end")
        line(x, 194, x + 510, 194)
        for value in (-20, 0, 20):
            offset = origin + 8 * value
            label(offset, 221, str(value).replace("-", "−"), 16, 400, "#51677a", "middle")
            out.append(f'<path d="M{offset},232V425" stroke="{"#8ea4af" if not value else "#e2eaed"}"/>')
        for k, r in enumerate(items):
            v = r["price_move_micro"]
            n = abs(v) * 8 / 1_000_000
            color = "#09726b" if v > 0 else "#b54b28"
            y = 246 + k * 47
            label(x, y + 18, "ZZ " + r["security_id"][-2:], 18, 700)
            out.append(
                f'<rect x="{origin if v > 0 else origin - n:.2f}" y="{y}" width="{n:.2f}" height="22" rx="3" fill="{color}"/>'
            )
            label(x + 510, y + 18, money(v), 19, 700, color, "end")
        line(x, 434, x + 510, 434)
        label(x, 471, "Сумма модулей", 18)
        label(
            x + 510,
            471,
            money(sum(abs(q["price_move_micro"]) for q in items)).lstrip("+"),
            20,
            700,
            anchor="end",
        )
        label(x, 509, "Итог переоценки", 20, 700)
        label(x + 510, 509, money(selected["price_move_micro"]), 23, 700, anchor="end")
    line(36, 538, 1108, 538)
    label(
        36,
        572,
        "В каждом году выбрана сессия H с наибольшей разницей между суммой модулей и модулем суммы",
        17,
        400,
        "#495f70",
    )
    label(
        36,
        600,
        "Коды ZZ вымышлены. Вклад равен числу акций до сделок, умноженному на изменение цены за сессию",
        17,
        400,
        "#495f70",
    )
    file.write_text("\n".join(out + ["</g></svg>"]) + "\n", encoding="utf-8")
