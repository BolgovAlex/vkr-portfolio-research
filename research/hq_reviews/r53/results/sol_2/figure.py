from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from html import escape

from attribution import MICRO


WIDTH, HEIGHT = 1400, 620
HIST = "#294e73"
BOOST = "#086c66"
GRID = "#dfe7ef"
ZERO = "#61768b"


def text(x, y, value, css, anchor="start", fill=None):
    color = f' fill="{fill}"' if fill else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" class="{css}" text-anchor="{anchor}"{color}>'
            f'{escape(str(value))}</text>')


def usd(micro, signed=False):
    value = Fraction(micro, MICRO)
    with localcontext() as ctx:
        ctx.prec = 50
        ctx.rounding = ROUND_HALF_EVEN
        sign = "+" if signed else ""
        return f"{Decimal(value.numerator) / value.denominator:{sign},.2f}".replace(",", " ").replace(".", ",")


def cash_panel(pair_assets, pair_totals):
    result = next(r for r in pair_totals if r["pair"] == "B-H")
    changes = {r["symbol"]: r["last_result_micro"] for r in pair_assets if r["pair"] == "B-H"}
    syy, vz = changes["SYY"], changes["VZ"]
    rest = result["last_result_micro"] - syy - vz
    january, full = result["jan_result_micro"], result["result_micro"]
    levels = (0, january, january + syy, january + syy + vz, full)
    spans = (*zip(levels[:-1], levels[1:], strict=True), (0, full))
    if january + syy + vz + rest != full:
        raise ValueError("Разрыв 03.02 не сошелся с вкладами на рисунке")
    labels = [("К 31.01",), ("SYY", "03.02"), ("VZ", "03.02"),
              ("Другие бумаги", "03.02"), ("К 03.02",)]
    centers = [155, 282, 409, 536, 663]

    def y(value):
        return 482 - 257 * (float(value) / MICRO + 100) / 900

    parts = [
        '<rect x="28" y="130" width="735" height="424" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(51, 166, "Бустинговый Келли минус исторический Келли", "panel-title"),
        text(51, 192, "Разность результата и вклады последней сессии, USD", "caption"),
    ]
    for tick in (-100, 0, 200, 400, 600, 800):
        at = y(tick * MICRO)
        color = ZERO if tick == 0 else GRID
        parts.extend([f'<path d="M 91 {at:.2f} H 731" stroke="{color}" stroke-width="1.25"/>',
                      text(83, at + 4, tick, "tick", "end")])
    for i, (start, stop) in enumerate(spans):
        x = centers[i]
        high, low = sorted((y(start), y(stop)))
        color = HIST if i in (0, 4) else BOOST
        parts.append(f'<rect x="{x - 30}" y="{high:.2f}" width="60" height="{low - high:.2f}" '
                     f'fill="{color}"/>')
        if i < 4:
            parts.append(f'<path d="M {x + 30} {y(stop):.2f} H {centers[i + 1] - 30}" '
                         f'stroke="{ZERO}" stroke-dasharray="4 3"/>')
        value = stop - start
        label_at = low + 16 if value < 0 else high - 8
        parts.append(text(x, label_at, usd(value, signed=True), "value", "middle", color))
        for line, label in enumerate(labels[i]):
            parts.append(text(x, 512 + 17 * line, label, "caption", "middle"))
    return parts


def error_panel(predictions):
    row = next(r for r in predictions if (r["pair"], r["rounding"]) == ("H-M", "once"))
    parts = [
        '<rect x="785" y="130" width="587" height="424" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(810, 166, "Исторический Келли минус Марковиц", "panel-title"),
        text(810, 192, "Абсолютная ошибка прогноза разности, USD, версия once", "caption"),
    ]
    for label, top, ceiling, step, field in (
        ("Сумма абсолютных ошибок выпусков", 235, 160, 40, "sum_abs_asset_errors_micro"),
        ("Ошибка итоговой разности", 398, 8, 2, "abs_error_micro"),
    ):
        left, right = 920, 1298
        parts.append(text(810, top, label, "small-title"))
        for tick in range(0, ceiling + 1, step):
            xx = left + (right - left) * tick / ceiling
            color = ZERO if tick == 0 else GRID
            parts.extend([f'<path d="M {xx:.2f} {top + 13} V {top + 84}" stroke="{color}"/>',
                          text(xx, top + 102, tick, "tick", "middle")])
        for i, (kind, name, color) in enumerate((("hist", "История", HIST), ("ml", "Бустинг", BOOST))):
            value = row[f"{kind}_{field}"]
            width = (right - left) * float(value) / (ceiling * MICRO)
            y = top + 21 + 32 * i
            parts.extend([
                text(left - 12, y + 14, name, "caption", "end"),
                f'<rect x="{left}" y="{y}" width="{width:.2f}" height="19" fill="{color}"/>',
                text(left + width + 8, y + 15, usd(value), "value", fill=color),
            ])
    return parts


def render(pair_assets, pair_totals, predictions):
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title description">',
        '<title id="title">Последняя сессия сменила порядок, ошибка зависит от масштаба сравнения</title>',
        '<desc id="description">Слева разность бустингового и исторического Келли до и после '
        'последней сессии. Справа ошибки прогноза разности исторического Келли и Марковица '
        'до и после взаимного погашения денежных ошибок отдельных выпусков.</desc>',
        '<style>'
        'text{font-family:Arial,Helvetica,sans-serif}'
        '.headline{font-weight:700;font-size:30px;fill:#162a3d}'
        '.subtitle{font-size:16px;fill:#364e65}'
        '.panel-title{font-weight:700;font-size:21px;fill:#162a3d}'
        '.small-title{font-weight:700;font-size:16px;fill:#162a3d}'
        '.caption{font-size:14px;fill:#405970}'
        '.tick{font-size:13px;fill:#405970}'
        '.value{font-size:15px;font-weight:700}'
        '</style>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f3f6f9"/>',
        text(30, 52, "Последняя сессия сменила порядок, ошибка зависит от масштаба сравнения", "headline"),
        text(30, 82, "США, 02.01-03.02.2020. Учет со старым составом до расходов второго пакета", "subtitle"),
    ]
    parts.extend(cash_panel(pair_assets, pair_totals))
    parts.extend(error_panel(predictions))
    parts.extend([
        text(30, 582, "Сумма ошибок выпусков складывает абсолютные ошибки до взаимного погашения", "caption"),
        text(30, 603, "Прогнозная ошибка относится к условному номинальному результату на одном интервале разработки",
             "caption"),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"
