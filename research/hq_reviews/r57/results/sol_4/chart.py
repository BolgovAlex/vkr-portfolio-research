"""График ценовой разницы при смене общего ориентира"""

from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path
from textwrap import wrap
from xml.sax.saxutils import escape


MICRO_PER_USD = 1_000_000
BLUE = "#315C84"
TEAL = "#007666"
ORANGE = "#A34817"
TEXT_STYLES = {
    "header": (30, 700, "#182738"),
    "subtitle": (18, 400, "#4B5F73"),
    "legend": (17, 400, "#314559"),
    "scenario": (18, 600, "#263648"),
    "rest": (17, 700, BLUE),
    "positive": (17, 700, TEAL),
    "negative": (17, 700, ORANGE),
    "total": (18, 700, "#263648"),
    "axis": (17, 400, "#53677B"),
}


def _amount(value: int, *, signed: bool = True, decimals: int = 2) -> str:
    sign = "+" if signed and value > 0 else ""
    dollars = Decimal(value) / MICRO_PER_USD
    localized = f"{dollars:,.{decimals}f}".translate(str.maketrans({",": "\u00a0", ".": ","}))
    return sign + localized


def _text(x: float, y: float, label: str, kind: str, anchor: str = "start") -> str:
    size, weight, color = TEXT_STYLES[kind]
    return (
        f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" font-weight="{weight}" '
        f'fill="{color}" text-anchor="{anchor}">{escape(label)}</text>'
    )


def _arrow(start: float, end: float, y: float, color: str) -> str:
    head = end - 9 if start < end else end + 9
    return (
        f'<path d="M{start:.2f} {y} H{head:.2f}" stroke="{color}" stroke-width="2"/>'
        f'<path d="M{head:.2f} {y - 5} L{end:.2f} {y} L{head:.2f} {y + 5} Z" fill="{color}"/>'
    )


def write_chart(
    path: Path | str,
    scenarios: Iterable[tuple[str, int, int]],
    price_total_micro: int,
) -> None:
    """Сохранить разложение одного ценового итога для каждого ориентира"""
    rows = [(wrap(label, width=28), timing, rest) for label, timing, rest in scenarios]
    if not rows or any(timing + rest != price_total_micro for _, timing, rest in rows):
        raise ValueError("Разложение расходится с полной ценовой разницей")

    width, plot_left, plot_right = 1200, 372, 1128
    lowest = min(0, price_total_micro, *(rest for _, _, rest in rows))
    highest = max(0, price_total_micro, *(rest for _, _, rest in rows))
    rough_step = max(MICRO_PER_USD, (highest - lowest + 3) // 4)
    power = 10 ** (len(str(rough_step)) - 1)
    tick_step = next(unit * power for unit in (1, 2, 5, 10) if unit * power >= rough_step)
    axis_min = lowest // tick_step * tick_step
    axis_max = max(axis_min + tick_step, -(-highest // tick_step) * tick_step)

    def position(value: int) -> float:
        return plot_left + (plot_right - plot_left) * (value - axis_min) / (axis_max - axis_min)

    row_height = max(78, 20 * max(len(label) for label, _, _ in rows) + 32)
    plot_top = 216
    first_row = 252
    axis_y = first_row + (len(rows) - 1) * row_height + 59
    height = axis_y + 66
    endpoint = position(price_total_micro)
    endpoint_anchor = "end" if endpoint > 980 else "start" if endpoint < 520 else "middle"
    endpoint_label = f"Сумма {_amount(price_total_micro)} USD"
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Arial, DejaVu Sans, sans-serif" '
        'role="img" aria-labelledby="title description">',
        '<title id="title">Разложение ценовой разницы по ориентирам</title>',
        '<desc id="description">Келли с бустингом минус календарный Марковиц, '
        f'{endpoint_label.lower()} для каждой строки</desc>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        _text(48, 55, "Разложение ценовой разницы по ориентирам", "header"),
        _text(49, 93, "Келли с бустингом минус календарный Марковиц", "subtitle"),
        _text(49, 120, "США, 31.12.2019-28.02.2020, 10 б.п. комиссии", "subtitle"),
        f'<path d="M50 159 H81" stroke="{BLUE}" stroke-width="7" stroke-linecap="round"/>',
        _text(95, 165, "Остальная ценовая часть", "legend"),
        _arrow(380, 407, 159, TEAL),
        _text(420, 165, "Вклад движения до закрытия", "legend"),
        _arrow(761, 734, 159, ORANGE),
        _text(775, 165, "Отрицательный вклад", "legend"),
    ]
    for tick in range(axis_min, axis_max + tick_step, tick_step):
        tick_x = position(tick)
        color = "#95A5B6" if tick == 0 else "#E1E8EF"
        lines.append(
            f'<path d="M{tick_x:.2f} {plot_top} V{axis_y}" stroke="{color}" stroke-width="1"/>'
        )
        lines.append(_text(tick_x, axis_y + 27, _amount(tick, signed=False, decimals=0), "axis", "middle"))
    lines.extend((
        f'<path d="M{plot_left} {axis_y} H{plot_right}" stroke="#A8B6C5" stroke-width="1"/>',
        f'<path d="M{endpoint:.2f} {plot_top} V{axis_y}" stroke="#66798D" '
        'stroke-width="1.5" stroke-dasharray="5 6"/>',
        _text(endpoint, plot_top - 13, endpoint_label, "total", endpoint_anchor),
        _text((plot_left + plot_right) / 2, axis_y + 52, "Ценовая разница, USD", "axis", "middle"),
    ))
    for index, (label, timing, rest) in enumerate(rows):
        y = first_row + index * row_height
        for line_index, line in enumerate(label):
            label_y = y + 8 + (line_index - (len(label) - 1) / 2) * 21
            lines.append(_text(49, label_y, line, "scenario"))

        rest_x = position(rest)
        lines.append(
            f'<path d="M{position(0):.2f} {y} H{rest_x:.2f}" stroke="{BLUE}" '
            'stroke-width="7" stroke-linecap="round"/>'
        )
        rest_label_x = rest_x + 6 if rest_x < plot_left + 86 else rest_x
        rest_anchor = "start" if rest_x < plot_left + 86 else "end"
        lines.append(_text(rest_label_x, y - 10, _amount(rest), "rest", rest_anchor))

        arrow_y = y + 18
        lines.append(
            f'<path d="M{rest_x:.2f} {y + 4} V{arrow_y}" '
            'stroke="#8294A7" stroke-width="1"/>'
        )
        kind, color = ("negative", ORANGE) if timing < 0 else ("positive", TEAL)
        if abs(rest_x - endpoint) < 14:
            lines.append(
                f'<circle cx="{endpoint:.2f}" cy="{arrow_y}" r="4" '
                f'fill="white" stroke="{color}" stroke-width="2"/>'
            )
        else:
            lines.append(_arrow(rest_x, endpoint, arrow_y, color))
        middle = (rest_x + endpoint) / 2
        if timing == 0:
            delta_anchor = "start" if endpoint < plot_right - 60 else "end"
            delta_x = endpoint + 12 if delta_anchor == "start" else endpoint - 12
        else:
            delta_anchor = "middle"
            clear_line = min(middle, endpoint - 39) if rest_x < endpoint else max(middle, endpoint + 39)
            delta_x = max(plot_left + 40, min(clear_line, plot_right - 40))
        lines.append(_text(delta_x, arrow_y + 22, _amount(timing), kind, delta_anchor))
    lines.append("</svg>")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
