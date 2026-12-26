from decimal import Decimal
from html import escape


WIDTH, HEIGHT = 1380, 620
LOCKED, RESTATED = "#255981", "#993e25"
MILLION = 1_000_000


def text(x, y, value, css, anchor="start", fill=None):
    color = f' fill="{fill}"' if fill else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" class="{css}" text-anchor="{anchor}"{color}>'
            f'{escape(str(value))}</text>')


def usd(micro, places=2, sign=False):
    prefix = "+" if sign else ""
    return f"{Decimal(micro) / MILLION:{prefix},.{places}f}".replace(",", " ").replace(".", ",")


def render(values, revisions):
    rows = [r for r in values if r["model"] == "B"]
    worst = max((r for r in revisions if r["model"] == "B"), key=lambda r: abs(r["revision_micro"]))
    first, last = rows[0], rows[-1]
    by_method = [
        ([r["locked_nav_micro"] for r in rows], LOCKED, "LOCKED"),
        ([r["restated_nav_micro"] for r in rows], RESTATED, "RESTATED"),
    ]
    limits = [nav for series, _, _ in by_method for nav in series]
    unit = 1000 * MILLION
    low = min(limits) // unit * unit
    high = (max(limits) + unit - 1) // unit * unit
    left, right, top, bottom = 111, 1158, 205, 475

    def x(tick):
        return left + (right - left) * tick / (len(rows) - 1)

    def y(nav):
        return bottom - (bottom - top) * (nav - low) / (high - low)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title description">',
        '<title id="title">Поздняя подстановка цены меняет итог одной сессии</title>',
        '<desc id="description">Две кривые стоимости бустингового Келли в искусственной '
        'сессии. LOCKED сохраняет сделки по версии на нулевом тике, RESTATED повторно '
        'проверяет условия сделок на доступной к тику редакции.</desc>',
        '<style>'
        'text{font-family:Arial,Helvetica,sans-serif}'
        '.headline{font-weight:700;font-size:31px;fill:#162a3d}'
        '.subtitle{font-size:17px;fill:#384d62}'
        '.caption{font-size:14px;fill:#41596d}'
        '.tick{font-size:13px;fill:#41596d}'
        '.value{font-size:17px;font-weight:700}'
        '</style>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#f3f6f9"/>',
        text(32, 54, "Поздняя подстановка цены меняет итог одной сессии", "headline"),
        text(32, 85, "Бустинговый Келли, США. Искусственная сессия S, стоимость счета в USD", "subtitle"),
        '<rect x="28" y="115" width="1324" height="429" rx="8" fill="#ffffff" stroke="#d8e1e8"/>',
        f'<path d="M 67 152 H 97" stroke="{LOCKED}" stroke-width="4"/>',
        text(107, 157, "LOCKED - фиксирует сделки", "caption"),
        f'<path d="M 355 152 H 385" stroke="{RESTATED}" stroke-width="4" stroke-dasharray="8 5"/>',
        text(395, 157, "RESTATED - пересматривает сделки", "caption"),
    ]
    for level in range(low, high + 1, unit):
        yy = y(level)
        parts.extend([f'<path d="M {left} {yy:.2f} H {right}" stroke="#dfe7ef"/>',
                      text(left - 11, yy + 4, usd(level, places=0), "tick", "end")])
    for tick in range(len(rows)):
        xx = x(tick)
        parts.extend([f'<path d="M {xx:.2f} {bottom} v 5" stroke="#60768b"/>',
                      text(xx, bottom + 21, tick, "tick", "middle")])
    xx = x(worst["tick"])
    parts.append(f'<path d="M {xx:.2f} {top} V {bottom}" stroke="#96a9b9" stroke-dasharray="4 4"/>')
    parts.append(text((left + right) / 2, 525, "Тик доступности редакции", "caption", "middle"))

    for series, color, name in by_method:
        points = f"M {x(0):.2f} {y(series[0]):.2f}" + "".join(
            f" H {x(i):.2f} V {y(nav):.2f}" for i, nav in enumerate(series[1:], start=1)
        )
        dashed = ' stroke-dasharray="8 5"' if name == "RESTATED" else ""
        parts.append(f'<path d="{points}" fill="none" stroke="{color}" stroke-width="3.5"{dashed}/>')
        for tick in (worst["tick"], last["tick"]):
            parts.append(f'<circle cx="{x(tick):.2f}" cy="{y(series[tick]):.2f}" r="4.3" fill="{color}"/>')
        parts.append(text(right + 14, y(series[-1]) + 6, usd(series[-1]), "value", fill=color))
    parts.extend([
        text(left + 8, y(first["locked_nav_micro"]) + 24, usd(first["locked_nav_micro"]), "value", fill=LOCKED),
        text(32, 571, f'На тике {worst["tick"]} выпуск {worst["security_id"]} дал '
                     f'{usd(worst["revision_micro"], sign=True)} USD к разности RESTATED минус LOCKED',
             "caption"),
        text(32, 595, "Обе кривые оценивают один входящий счет при разных правилах обработки редакций", "caption"),
        "</svg>",
    ])
    return "\n".join(parts) + "\n"
