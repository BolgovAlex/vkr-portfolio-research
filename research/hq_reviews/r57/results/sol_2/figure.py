from html import escape


from chapter import cash, chapter_data, number
from ledger import MICRO


WIDTH, HEIGHT = 1250, 575
BLUE = "#2269A3"
GREEN = "#007666"
RUST = "#A34817"
GRAY = "#51677a"
GRID = "#dce5ed"


def text(x, y, value, css, anchor="start", fill=None):
    color = f' fill="{fill}"' if fill else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" class="{css}"{color}>'
            f'{escape(str(value))}</text>')


def axes(left, right, y, ticks):
    parts = []
    for value, label in ticks:
        yy = y(value)
        color = GRAY if value == 0 else GRID
        parts.extend([f'<path d="M {left} {yy:.2f} H {right}" stroke="{color}" stroke-width="1.25"/>',
                      text(left - 8, yy + 5, label, "tick", "end")])
    return parts


def capital_panel(total):
    left, right, top, bottom = 99, 580, 219, 440
    centers = [151, 270, 389, 508]

    def y(value):
        return bottom - (bottom - top) * float(value) / (2500 * MICRO)

    parts = [
        '<rect x="25" y="130" width="579" height="379" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(45, 164, "Разложение разницы в капитале", "panel-title"),
        text(45, 191, "Накопленные денежные вклады, USD", "caption"),
    ]
    parts.extend(axes(left, right, y, [(v * MICRO, number(v, 0)) for v in range(0, 2501, 500)]))
    price, income, charge = [total[f"{k}_micro"] for k in ("price", "income", "charge")]
    sum_ = total["end_gap_micro"]
    spans = ((0, price), (price, price + income), (price + income, sum_), (0, sum_))
    for i, (start, stop) in enumerate(spans):
        x = centers[i]
        upper, lower = sorted((y(start), y(stop)))
        color = GREEN if i == 0 else BLUE if i == 3 else RUST
        parts.append(f'<rect x="{x - 26}" y="{upper:.2f}" width="52" height="{lower - upper:.2f}" '
                     f'fill="{color}"/>')
        if i < 3:
            parts.append(f'<path d="M {x + 26} {y(stop):.2f} H {centers[i + 1] - 26}" '
                         f'stroke="{GRAY}" stroke-dasharray="3 4"/>')
        parts.append(text(x, upper - 8, cash(stop - start, True), "value", "middle", color))
    for x, label in zip(centers, ("Цены", "Права", "Расходы", "Итог"), strict=True):
        parts.append(text(x, 476, label, "caption", "middle"))
    return parts


def monthly_panel(january, february, total):
    left, right, top, bottom = 705, 1207, 219, 440
    centers = [785, 949, 1113]

    def y(value):
        return bottom - (bottom - top) * (float(value) + 32) / 282

    parts = [
        '<rect x="630" y="130" width="595" height="379" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(650, 164, "Различие логарифмов роста по месяцам", "panel-title"),
        text(650, 191, "Разность логарифмических приростов, б.п.", "caption"),
    ]
    parts.extend(axes(left, right, y, [(v, number(v, 0)) for v in range(0, 251, 50)]))
    for i, (label, value, color) in enumerate((
        ("Январь", january["actual_month_log_gap_bp"], RUST),
        ("Февраль", february["actual_month_log_gap_bp"], GREEN),
        ("Среднее", total["mean_bp"], BLUE),
    )):
        x = centers[i]
        high, low = sorted((y(0), y(value)))
        parts.extend([
            f'<rect x="{x - 29}" y="{high:.2f}" width="58" height="{low - high:.2f}" fill="{color}"/>',
            text(x, high - 8 if value > 0 else low + 18, number(value, signed=True), "value", "middle", color),
            text(x, 476, label, "caption", "middle"),
        ])
    return parts


def render(tables):
    _, pairs, time, _ = chapter_data(tables)
    key = ("B-M", 10, "MARK")
    total = pairs[(*key, "WHOLE")]
    jan = time[(*key, "JAN")]
    feb = time[(*key, "FEB")]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title description">',
        '<title id="title">Откуда взялась меньшая потеря Келли с бустингом</title>',
        '<desc id="description">Слева денежная разность капитала Келли с бустингом и Марковица '
        'разложена на ценовую часть, начисленные права и расходы. Справа разность логарифмического '
        'роста за январь, февраль и в среднем за два месяца.</desc>',
        '<style>'
        'text{font-family:Arial,Helvetica,sans-serif}'
        '.headline{font-weight:700;font-size:31px;fill:#162a3d}'
        '.subtitle{font-size:18px;fill:#344e62}'
        '.panel-title{font-weight:700;font-size:22px;fill:#162a3d}'
        '.caption{font-size:16px;fill:#405970}'
        '.tick{font-size:16px;fill:#405970}'
        '.value{font-size:17px;font-weight:700}'
        '</style>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
        text(25, 52, "Откуда взялась меньшая потеря Келли с бустингом", "headline"),
        text(25, 84, "Келли с бустингом минус Марковиц, 31.12.2019-28.02.2020, США, тариф 10 б.п. за сторону",
             "subtitle"),
    ]
    parts.extend(capital_panel(total))
    parts.extend(monthly_panel(jan, feb, total))
    parts.extend([
        text(25, 543, "Февральский рост каждой книги отсчитывается от ее собственной стоимости на 31.01",
             "caption"),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"
