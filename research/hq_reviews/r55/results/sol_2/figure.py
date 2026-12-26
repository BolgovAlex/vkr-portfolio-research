from decimal import Decimal
from fractions import Fraction
from html import escape

from ledger import BASE_FEE, CENT, MICRO
from risk import max_drawdown


WIDTH, HEIGHT = 1400, 632
HIST, BOOST, MARK = "#285782", "#086e66", "#9d4b28"
SHORTCUT = "#9d4b28"
ZERO = "#61768a"
GRID = "#dfe7ef"


def text(x, y, value, css, anchor="start", fill=None):
    color = f' fill="{fill}"' if fill else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" class="{css}"{color}>'
            f'{escape(str(value))}</text>')


def decimal_label(value, places):
    r = Fraction(value)
    return f"{Decimal(r.numerator) / Decimal(r.denominator):,.{places}f}".replace(",", " ").replace(".", ",")


def axes(left, right, y, ticks, x_ticks=True):
    parts = []
    for value, label in ticks:
        yy = y(value)
        color = ZERO if value == 0 else GRID
        parts.extend([f'<path d="M {left} {yy:.2f} H {right}" stroke="{color}" stroke-width="1.2"/>',
                      text(left - 10, yy + 4, label, "tick", "end")])
    if x_ticks:
        for tick in range(0, 51, 10):
            xx = left + (right - left) * tick / 50
            parts.extend([f'<path d="M {xx:.2f} 470 v 5" stroke="{ZERO}"/>',
                          text(xx, 493, tick, "tick", "middle")])
        parts.append(text((left + right) / 2, 519, "Ставка, б.п. за сторону", "caption", "middle"))
        at_ten = left + (right - left) / 5
        parts.append(f'<path d="M {at_ten:.2f} 218 V 470" stroke="#90a3b6" stroke-dasharray="4 4"/>')
    return parts


def line(points, color, dashed=False):
    pairs = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    dash = ' stroke-dasharray="8 5"' if dashed else ""
    return f'<polyline points="{pairs}" fill="none" stroke="{color}" stroke-width="3"{dash}/>'


def legend(x, y, label, color, dashed=False):
    return [line(((x, y - 5), (x + 25, y - 5)), color, dashed),
            text(x + 33, y, label, "caption")]


def reserves_panel(thresholds):
    start, stop = 101, 646

    def x(rate):
        return start + (stop - start) * float(rate) / 50

    def y(dollars):
        return 470 - 252 * (float(dollars) + 80) / 640

    parts = [
        '<rect x="28" y="126" width="650" height="421" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(51, 161, "Остаток после второго резерва", "panel-title"),
        text(51, 186, "Условная касса за вычетом резерва на 31.01, USD", "caption"),
    ]
    parts.extend(axes(start, stop, y, [(v, str(v)) for v in (-50, 0, 100, 200, 300, 400, 500)]))
    rows = {r["model"]: r for r in thresholds if r["target"] == "PACKAGE" and r["signal"] == "2020-01-31"}
    for i, (book, name, color) in enumerate((
        ("H", "Исторический Келли", HIST), ("B", "Бустинговый Келли", BOOST), ("M", "Марковиц", MARK),
    )):
        row = rows[book]

        def margin(fee):
            return Fraction(row["cash_at_0_micro"] - CENT * row["limit_u"]
                            - fee * (row["cash_u"] + row["limit_u"]), MICRO)

        edge = min(50, row["fee_bp"])
        parts.append(line(((x(0), y(margin(0))), (x(edge), y(margin(edge)))), color))
        if edge < 50:
            parts.append(line(((x(edge), y(margin(edge))), (x(50), y(margin(50)))), color, True))
            parts.append(f'<circle cx="{x(edge):.2f}" cy="{y(0):.2f}" r="4" fill="{color}"/>')
        parts.extend(legend(54 + i * 198, 208, name, color))
    return parts


def drawdown_panel(curves, base):
    start, stop = 779, 1285
    book = next(r for r in curves if r["model"] == "B")

    def x(rate):
        return start + (stop - start) * float(rate) / 50

    def y(percent):
        return 470 - 252 * (float(percent) - 5.2) / 1.0

    parts = [
        '<rect x="702" y="126" width="670" height="421" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(725, 161, "Просадка бустингового Келли", "panel-title"),
        text(725, 186, "Максимальное снижение от предшествующего пика, %", "caption"),
    ]
    ticks = [Fraction(n, 5) for n in range(26, 32)]
    parts.extend(axes(start, stop, y, [(n, decimal_label(n, 1)) for n in ticks]))
    true_path, shortcut_path = [], []
    for i in range(101):
        fee = Fraction(i, 2)
        peak = book["peak_at_0_micro"] + fee * book["peak_slope_micro_per_bp"]
        trough = book["trough_at_0_micro"] + fee * book["trough_slope_micro_per_bp"]
        depth = Fraction(peak - trough, peak)
        amended = [*base["B"][:-1], dict(base["B"][-1], nav_micro=trough)]
        shortcut, _, _ = max_drawdown(amended)
        true_path.append((x(fee), y(100 * depth)))
        shortcut_path.append((x(fee), y(100 * shortcut)))
    parts.extend([
        line(true_path, BOOST), line(shortcut_path, SHORTCUT, True),
        text(stop + 10, true_path[-1][1] + 4, decimal_label(100 * depth, 2) + "%", "value", fill=BOOST),
        text(stop + 10, shortcut_path[-1][1] + 4, decimal_label(100 * shortcut, 2) + "%", "value", fill=SHORTCUT),
    ])
    parts.extend(legend(729, 208, "Дневной счет", BOOST))
    parts.extend(legend(929, 208, f"Только последняя оценка, база {BASE_FEE} б.п.", SHORTCUT, True))
    return parts


def render(thresholds, curves, base):
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title description">',
        '<title id="title">Денежный предел и просадка при замене комиссии</title>',
        '<desc id="description">Слева доступность второго резерва при разных ставках. '
        'Справа истинная максимальная просадка фиксированного бустингового портфеля '
        'и результат поправки тарифа только к последней оценке.</desc>',
        '<style>'
        'text{font-family:Arial,Helvetica,sans-serif}'
        '.headline{font-weight:700;font-size:30px;fill:#162a3d}'
        '.subtitle{font-size:16px;fill:#384d62}'
        '.panel-title{font-weight:700;font-size:21px;fill:#162a3d}'
        '.caption{font-size:13px;fill:#41596d}'
        '.tick{font-size:13px;fill:#41596d}'
        '.value{font-size:16px;font-weight:700}'
        '</style>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f3f6f9"/>',
        text(32, 54, "Денежный предел и просадка при замене комиссии", "headline"),
        text(32, 84, "США, 31.12.2019-28.02.2020. Оценка по двум сохраненным пакетам заявок", "subtitle"),
    ]
    parts.extend(reserves_panel(thresholds))
    parts.extend(drawdown_panel(curves, base))
    parts.extend([
        text(32, 574, "Слева пунктир показывает дефицит резерва. Касание нулевой линии допустимо", "caption"),
        text(32, 597, "Вертикальные линии отмечают 10 б.п. Основной расчет переносит комиссию на все затронутые оценки",
             "caption"),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"
