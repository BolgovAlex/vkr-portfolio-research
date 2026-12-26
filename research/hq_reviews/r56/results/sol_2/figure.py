from decimal import Decimal
from fractions import Fraction
from html import escape


WIDTH, HEIGHT = 1400, 605
BOOST, MARK = "#096c65", "#9d4929"
BLUE, GRID, ZERO = "#2c567c", "#e0e8ef", "#5a738a"


def text(x, y, value, css, anchor="start", fill=None):
    color = f' fill="{fill}"' if fill else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" class="{css}"{color}>'
            f'{escape(str(value))}</text>')


def decimal_label(value, places, signed=False):
    r = Fraction(value)
    sign = "+" if signed else ""
    return f"{Decimal(r.numerator) / Decimal(r.denominator):{sign},.{places}f}".replace(",", " ").replace(".", ",")


def line(points, color, dashed=False):
    pairs = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    dash = ' stroke-dasharray="7 4"' if dashed else ""
    return f'<polyline points="{pairs}" fill="none" stroke="{color}" stroke-width="3"{dash}/>'


def growth_panel(rows):
    left, right = 360, 613

    def x(v):
        return left + (right - left) * float(v) / 0.7

    parts = [
        '<rect x="28" y="126" width="650" height="384" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(51, 163, "Как условный выход меняет разницу роста", "panel-title"),
        text(51, 190, "Сдвиг среднего за месяц, логарифмические б.п., тариф 10 б.п.", "caption"),
    ]
    for t in (0, 2, 4, 6):
        xx = x(Fraction(t, 10))
        stroke = ZERO if t == 0 else GRID
        parts.extend([f'<path d="M {xx:.2f} 223 V 440" stroke="{stroke}"/>',
                      text(xx, 463, decimal_label(Fraction(t, 10), 1), "tick", "middle")])
    labels = {"B-H": "Бустинговый Келли - исторический Келли",
              "H-M": "Исторический Келли - Марковиц",
              "B-M": "Бустинговый Келли - Марковиц"}
    for i, row in enumerate(r for r in rows if r["fee_bp"] == 10):
        y = 257 + 68 * i
        value = row["mean_shift_bp"]
        xx = x(value)
        parts.extend([
            text(52, y + 5, labels[row["pair"]], "label"),
            f'<rect x="{min(left, xx):.2f}" y="{y - 10}" width="{abs(xx - left):.2f}" height="20" fill="{BLUE}"/>',
            text(xx + 7, y + 5, decimal_label(value, 4, signed=True), "value", fill=BLUE),
        ])
    return parts


def depth(curve, fee):
    peak = curve["peak_at_0_micro"] + fee * curve["peak_slope_micro_per_bp"]
    trough = curve["trough_at_0_micro"] + fee * curve["trough_slope_micro_per_bp"]
    return Fraction(peak - trough, peak)


def risk_panel(curves):
    left, right, bottom = 779, 1294, 439

    def x(rate):
        return left + (right - left) * float(rate) / 50

    def y(change):
        return bottom - 224 * float(change) / 0.30

    parts = [
        '<rect x="703" y="126" width="669" height="384" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        text(725, 163, "Сколько выход добавляет к просадке", "panel-title"),
        text(725, 190, "Разность максимальных просадок, п.п.", "caption"),
    ]
    for i in range(7):
        amount = Fraction(i, 20)
        yy = y(amount)
        stroke = ZERO if i == 0 else GRID
        parts.extend([f'<path d="M {left} {yy:.2f} H {right}" stroke="{stroke}"/>',
                      text(left - 9, yy + 4, decimal_label(amount, 2), "tick", "end")])
    for t in range(0, 51, 10):
        xx = x(t)
        parts.extend([f'<path d="M {xx:.2f} {bottom} v 5" stroke="{ZERO}"/>',
                      text(xx, 463, t, "tick", "middle")])
    ten = x(10)
    parts.append(f'<path d="M {ten:.2f} 215 V {bottom}" stroke="#90a3b6" stroke-dasharray="4 4"/>')
    parts.append(text((left + right) / 2, 485, "Ставка, б.п. за сторону", "caption", "middle"))
    for i, (book, label, color) in enumerate((
        ("B", "Бустинговый Келли", BOOST), ("M", "Марковиц", MARK),
    )):
        old = next(r for r in curves if (r["model"], r["valuation"]) == (book, "MARK"))
        end = next(r for r in curves if (r["model"], r["valuation"]) == (book, "EXIT_ESTIMATE"))
        cap = end["fixed_until_bp"]
        ticks = sorted({Fraction(j, 2) for j in range(101)} | {cap})
        points = [(rate, (depth(end, rate) - depth(old, rate)) * 100) for rate in ticks]
        parts.append(line([(x(t), y(d)) for t, d in points if t <= cap], color))
        if cap < 50:
            parts.append(line([(x(t), y(d)) for t, d in points if t >= cap], color, True))
        label_x = 817 + 190 * i
        parts.extend([
            line(((label_x, 206), (label_x + 23, 206)), color),
            text(label_x + 30, 210, label, "caption"),
            text(right + 7, y(points[-1][1]) + 4, decimal_label(points[-1][1], 3), "value", fill=color),
        ])
    return parts


def render(growth, risk):
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title description">',
        '<title id="title">Стоимость и риск при условной продаже остатка</title>',
        '<desc id="description">Слева прибавка к попарным средним логарифмическим разностям роста '
        'при 10 базисных пунктах. Справа прибавка к максимальной просадке из-за условного выхода.</desc>',
        '<style>'
        'text{font-family:Arial,Helvetica,sans-serif}'
        '.headline{font-weight:700;font-size:30px;fill:#162a3d}'
        '.subtitle{font-size:17px;fill:#384d62}'
        '.panel-title{font-weight:700;font-size:20px;fill:#162a3d}'
        '.caption{font-size:13px;fill:#41596d}'
        '.label{font-size:14px;fill:#233b53}'
        '.tick{font-size:13px;fill:#41596d}'
        '.value{font-size:15px;font-weight:700}'
        '</style>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f3f6f9"/>',
        text(32, 54, "Стоимость и риск при условной продаже остатка", "headline"),
        text(32, 84, "США, 31.12.2019-28.02.2020. Только оценка остатка на заключительном закрытии", "subtitle"),
    ]
    parts.extend(growth_panel(growth))
    parts.extend(risk_panel(risk))
    parts.extend([
        text(32, 535, "В расчете роста меняется только граница 28.02. Тариф начисляется один раз на оценку остатка",
             "caption"),
        text(32, 558, "Пунктир у Марковица отмечает PRO_FORMA после предела финансирования двух прежних пакетов",
             "caption"),
        text(32, 581, "Прибавки к просадке показаны относительно расчета по отметке при той же ставке", "caption"),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"
