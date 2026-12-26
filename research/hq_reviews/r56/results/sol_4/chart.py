"""Иллюстрация к оценке издержек выхода при общей глубине первого уровня"""

from pathlib import Path
from xml.sax.saxutils import escape


STRATEGIES = (
    ("H", "Исторический Келли", "#244f82", ""),
    ("B", "Келли с бустингом", "#a34f20", ' stroke-dasharray="2 5"'),
    ("M", "Календарный Марковиц", "#087467", ' stroke-dasharray="8 5"'),
)
MICRO_PER_USD = 1_000_000


def _tick_step(span, intervals):
    target = max(1, (span + intervals - 1) // intervals)
    base = 10 ** (len(str(target)) - 1)
    return next(
        step
        for step in (base, 2 * base, 5 * base // 2, 5 * base, 10 * base)
        if step >= target
    )


def _money(amount):
    whole, micro = divmod(abs(amount), MICRO_PER_USD)
    sign = "-" if amount < 0 else ""
    if micro == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole},{micro:06d}".rstrip("0")


def _text(x, y, value, *, style="", anchor="start"):
    return (
        f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" '
        f'class="{style}">{escape(value)}</text>'
    )


def write_chart(path, excess, thresholds):
    """Рисует разницу между потерей из-за глубины и комиссией по отметкам"""
    max_depth = len(excess["H"]) - 1
    common_depth = max(thresholds.values())
    bottom_value = min(0, *(min(series) for series in excess.values()))
    top_value = max(0, *(max(series) for series in excess.values()))
    y_step = _tick_step(top_value - bottom_value, 5)
    bottom_value = (bottom_value // y_step) * y_step
    top_value = max(bottom_value + y_step, -(-top_value // y_step) * y_step)
    left, right, top, bottom = 78, 830, 142, 372

    def x(depth):
        return left + (right - left) * depth / max(1, max_depth)

    def y(value):
        return bottom - (bottom - top) * (value - bottom_value) / (top_value - bottom_value)

    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="880" height="508" '
        'viewBox="0 0 880 508" role="img" aria-labelledby="title description">',
        '<title id="title">Глубина первого уровня и издержки выхода</title>',
        '<desc id="description">Условная оценка остатков на закрытии 28 февраля 2020. '
        'При ставке 10 б.п. и уступке 50 центов неположительный результат показывает, что потеря из-за второго '
        f'уровня укладывается в комиссию по отметкам. Общий порог {common_depth}</desc>',
        """<style>
        text { font-family: Arial, "DejaVu Sans", sans-serif; font-size: 15px; fill: #192836; }
        .muted, .ticks, .detail { fill: #45596a; }
        .ticks, .detail { font-size: 13px; }
        .axis, .legend-title { font-weight: 700; }
        .marker { fill: #334d63; font-size: 13px; font-weight: 700; }
        </style>""",
        '<rect width="880" height="508" fill="#ffffff"/>',
        '<text x="40" y="45" style="font-size:29px;font-weight:700">Глубина первого уровня и издержки выхода</text>',
        _text(40, 72, "Условная оценка на 28.02.2020, комиссия 10 б.п., уступка 50 центов",
              style="muted"),
        _text(40, 109, "Потеря из-за второго уровня за вычетом комиссии по отметкам, USD",
              style="axis"),
    ]

    for value in range(bottom_value, top_value + 1, y_step):
        tick_y = y(value)
        color = "#7a8a9a" if value == 0 else "#dce5eb"
        svg.append(f'<path d="M {left} {tick_y:.2f} H {right}" stroke="{color}" fill="none"/>')
        svg.append(_text(left - 9, tick_y + 4, _money(value), style="ticks", anchor="end"))

    svg.append(f'<path d="M {left} {top} V {bottom} H {right}" stroke="#bac8d1" fill="none"/>')
    marker = x(common_depth)
    svg.extend([
        f'<path d="M {marker:.2f} {top} V {bottom}" fill="none" stroke="#698194" '
        'stroke-dasharray="5 5"/>',
        _text(min(max(marker, left + 83), right - 83), top - 8,
              f"Общий порог {common_depth}", style="marker", anchor="middle"),
    ])

    x_step = _tick_step(max_depth, 7)
    depth_ticks = list(range(0, max_depth + 1, x_step))
    if max_depth != depth_ticks[-1]:
        if len(depth_ticks) > 1 and x(max_depth) - x(depth_ticks[-1]) < 36:
            depth_ticks.pop()
        depth_ticks.append(max_depth)
    for depth in depth_ticks:
        tick_x = x(depth)
        svg.append(f'<path d="M {tick_x:.2f} {bottom} v 5" stroke="#7a8a9a"/>')
        svg.append(_text(tick_x, bottom + 21, str(depth), style="ticks", anchor="middle"))
    svg.append(_text((left + right) / 2, 423, "Глубина первого уровня на выпуск, акций",
                     style="axis", anchor="middle"))

    for model, _, color, dash in STRATEGIES:
        series = excess[model]
        points = " ".join(f"{x(depth):.2f},{y(value):.2f}" for depth, value in enumerate(series))
        threshold = thresholds[model]
        svg.extend([
            f'<polyline points="{points}" stroke="{color}" stroke-width="2.8" '
            f'stroke-linejoin="round" fill="none"{dash}/>',
            f'<circle cx="{x(threshold):.2f}" cy="{y(series[threshold]):.2f}" r="3.7" '
            f'fill="white" stroke="{color}" stroke-width="2"/>',
        ])

    for index, (model, name, color, dash) in enumerate(STRATEGIES):
        card = 40 + index * 270
        svg.extend([
            f'<rect x="{card}" y="446" width="254" height="52" rx="8" fill="#f1f5f8"/>',
            f'<path d="M {card + 12} 463 h 27" stroke="{color}" stroke-width="2.8" '
            f'fill="none"{dash}/>',
            _text(card + 47, 468, name, style="legend-title"),
            _text(card + 47, 487, f"Порог {thresholds[model]}", style="detail"),
        ])
    svg.append("</svg>")
    Path(path).write_text("\n".join(svg) + "\n", encoding="utf-8", newline="\n")
