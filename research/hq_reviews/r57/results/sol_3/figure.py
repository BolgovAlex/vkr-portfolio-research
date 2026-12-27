"""SVG для главы, сдвиг разрыва при переходе к условным выплатам."""

from decimal import Decimal
from fractions import Fraction
from html import escape


def decimal_text(value, precision=2):
    return f"{value:,.{precision}f}".replace(",", " ").replace(".", ",")


def usd(micro):
    return decimal_text(Decimal(micro) / 1_000_000)


def signed_usd(micro):
    return ("+" if micro > 0 else "") + usd(micro)


def write_figure(path, reversals, months):
    navy, gray = "#1B3048", "#495C70"
    grid, zero = "#D3DFEA", "#8599AD"
    rights, paid = "#2269A3", "#A34817"
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="542" viewBox="0 0 1200 542" role="img" aria-labelledby="title description">',
        '<title id="title">Влияние открытых дивидендных прав на разрыв двух стратегий</title>',
        '<desc id="description">Слева четыре январских закрытия со сменой лидера при учете только выплат. Справа сдвиг разницы стоимости за январь, февраль и весь срок</desc>',
        '<rect width="1200" height="542" fill="white"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
    ]

    def label(x, y, value, size=17, fill=navy, align="start", bold=False):
        weight = 700 if bold else 400
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{align}" font-weight="{weight}">{escape(value)}</text>')

    def line(x1, y1, x2, y2, fill, width=1):
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{fill}" stroke-width="{width}"/>')

    def dot(x, y, fill):
        parts.append(f'<circle cx="{x}" cy="{y}" r="6" fill="{fill}"/>')

    label(44, 49, "Как дивидендные права меняют разрыв в стоимости", 31, bold=True)
    label(44, 81, "Келли с бустингом минус календарный Марковиц, США, 31.12.2019 - 28.02.2020, тариф 10 б.п.", 17, gray)
    line(44, 104, 1156, 104, grid)
    label(44, 141, "Закрытия со сменой лидера", 22, bold=True)
    label(44, 169, "Разность стоимости к закрытию, USD", 17, gray)
    label(704, 141, "Сдвиг разрыва за период", 22, bold=True)
    label(704, 169, "Платежная оценка минус оценка с правами, USD", 17, gray)
    line(678, 127, 678, 474, grid)

    dot(52, 200, rights)
    label(68, 206, "С правами", fill=rights, bold=True)
    dot(206, 200, paid)
    label(222, 206, "Только выплаты", fill=paid, bold=True)

    def x_left(amount):
        return round(122 + 509 * (Fraction(amount, 1_000_000) + 90) / 180)

    def x_right(amount):
        return round(821 + 320 * (Fraction(amount, 1_000_000) + 36) / 132)

    for t in (-80, -40, 0, 40, 80):
        x = x_left(t * 1_000_000)
        line(x, 227, x, 431, zero if t == 0 else grid, 2 if t == 0 else 1)
        label(x, 456, str(t), 16, gray, "middle")
    for t in (-30, 0, 30, 60, 90):
        x = x_right(t * 1_000_000)
        line(x, 227, x, 431, zero if t == 0 else grid, 2 if t == 0 else 1)
        label(x, 456, str(t), 16, gray, "middle")

    for slot, row in enumerate(reversals):
        y = 247 + 51 * slot
        date = row["end"]
        label(44, y + 6, f"{date[8:]}.{date[5:7]}", fill=gray)
        a, b = (row[k] for k in ("mark_gap_micro", "payment_proxy_gap_micro"))
        ax, bx = x_left(a), x_left(b)
        line(ax, y, bx, y, "#9AAABD", 3)
        dot(ax, y, rights)
        dot(bx, y, paid)
        label(ax - 12, y + 6, signed_usd(a), 16, rights, "end", True)
        label(bx + 12, y + 6, signed_usd(b), 16, paid, bold=True)

    for slot, (period, row) in enumerate(zip(("Январь", "Февраль", "Весь срок"), months, strict=True)):
        y = 257 + 68 * slot
        amount = row["payment_proxy_effect_micro"]
        label(704, y + 6, period, fill=gray)
        a, b = sorted((x_right(0), x_right(amount)))
        parts.append(f'<rect x="{a}" y="{y - 10}" width="{b - a}" height="20" rx="3" fill="{paid}"/>')
        x = b + 8 if amount > 0 else a
        label(x, y + (6 if amount > 0 else -16), signed_usd(amount), 17, paid, bold=True)

    line(44, 482, 1156, 482, grid)
    label(44, 513, "Слева положительный разрыв означает преимущество Келли с бустингом", 16, gray)
    parts.extend(("</g>", "</svg>"))
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
