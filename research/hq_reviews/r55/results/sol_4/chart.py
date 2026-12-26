from html import escape
from pathlib import Path


STRATEGIES = (
    ("H", "Исторический Келли", "#005b80", ""),
    ("B", "Келли с бустингом", "#a34700", ' stroke-dasharray="10 5"'),
    ("M", "Календарный Марковиц", "#32623c", ' stroke-dasharray="3 5"'),
)


def _dollars(micro, *, signed=False):
    units, remainder = divmod(abs(micro), 1_000_000)
    number = str(units)
    if remainder:
        number += "," + f"{remainder:06d}".rstrip("0")
    prefix = "-" if micro < 0 else "+" if signed and micro > 0 else ""
    return prefix + number


def _tick_step(span):
    raw = max(1, (span + 4) // 5)
    scale = 10 ** (len(str(raw)) - 1)
    return next(scale * unit for unit in (1, 2, 5, 10) if scale * unit >= raw)


def _text(x, y, label, style="", anchor="start"):
    return (
        f'<text x="{x:.2f}" y="{y:.2f}" class="{style}" '
        f'text-anchor="{anchor}">{escape(label)}</text>'
    )


def write_chart(path, curves, targets, minimax_k, crossings):
    """Показывает отклонение уступки от повышения комиссии на 7 б.п."""
    max_step = len(curves["H"]) - 1
    marked_steps = [minimax_k]
    marked_steps.extend(step for step in crossings.values() if step is not None)
    last_mark = max(marked_steps)
    shown_until = min(max_step, last_mark + max(1, (last_mark + 5) // 6))
    deviations = {
        model: [value - targets[model] for value in curves[model][:shown_until + 1]]
        for model, *_ in STRATEGIES
    }
    low = min(0, *(min(values) for values in deviations.values()))
    high = max(0, *(max(values) for values in deviations.values()))
    tick = _tick_step(high - low)
    low = (low // tick) * tick
    high = max(low + tick, -(-high // tick) * tick)

    left, right, top, bottom = 106, 988, 153, 380

    def x(step):
        return left + (right - left) * step / max(1, shown_until)

    def y(value):
        return bottom - (bottom - top) * (value - low) / (high - low)

    title = "Уступка по цене и надбавка к комиссии"
    subtitle = "Два сохраненных пакета, фиксированные количества"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="578" '
        'viewBox="0 0 1040 578" role="img" aria-labelledby="title description">',
        f'<title id="title">{title}</title>',
        '<desc id="description">Издержки при общей уступке в целых центах до лимита '
        f'минус надбавка к комиссии в 7 б.п. Общий шаг {minimax_k} ц дает '
        'наименьшее максимальное отклонение по трем стратегиям</desc>',
        """<style>
        text { font-family: Arial, "DejaVu Sans", sans-serif; fill: #172433; font-size: 15px; }
        .axis, .card-title { font-weight: 700; }
        .muted, .ticks, .foot { fill: #3d5065; }
        .ticks, .foot { font-size: 13px; }
        .marker { fill: #3b4e65; font-size: 14px; font-weight: 700; }
        </style>""",
        '<rect width="1040" height="578" fill="white"/>',
        f'<text x="48" y="47" style="font-size:30px; font-weight:700">{title}</text>',
        _text(48, 77, subtitle, "muted"),
        _text(48, 113, "Отклонение от надбавки в 7 б.п., USD", "axis"),
    ]

    for value in range(low, high + 1, tick):
        color = "#748398" if value == 0 else "#dce4ec"
        svg.append(
            f'<path d="M {left} {y(value):.2f} H {right}" stroke="{color}" fill="none"/>'
        )
        svg.append(_text(left - 13, y(value) + 5, _dollars(value), "ticks", "end"))

    svg.append(f'<path d="M {left} {top} V {bottom} H {right}" stroke="#adbac8" fill="none"/>')
    marker = x(minimax_k)
    svg.extend([
        f'<path d="M {marker:.2f} {top} V {bottom}" fill="none" stroke="#698098" '
        'stroke-width="1.5" stroke-dasharray="5 5"/>',
        _text(min(max(marker, left + 92), right - 92), 139,
              f"Общий шаг {minimax_k} ц", "marker", "middle"),
    ])

    x_stride = max(1, (shown_until + 7) // 8)
    steps = list(range(0, shown_until + 1, x_stride))
    if shown_until not in steps:
        if len(steps) > 1 and x(shown_until) - x(steps[-1]) < 40:
            steps.pop()
        steps.append(shown_until)
    for step in steps:
        svg.append(f'<path d="M {x(step):.2f} {bottom} v 6" stroke="#748398" fill="none"/>')
        svg.append(_text(x(step), bottom + 24, str(step), "ticks", "middle"))
    svg.append(_text((left + right) / 2, 434, "Неблагоприятная уступка, центы за акцию",
                     "axis", "middle"))

    for model, _, color, dash in STRATEGIES:
        values = deviations[model]
        points = " ".join(f"{x(step):.2f},{y(value):.2f}" for step, value in enumerate(values))
        svg.append(
            f'<polyline points="{points}" stroke="{color}" stroke-width="2.8" '
            f'stroke-linejoin="round" fill="none"{dash}/>'
        )
        svg.append(
            f'<circle cx="{marker:.2f}" cy="{y(values[minimax_k]):.2f}" r="3.5" fill="{color}"/>'
        )
        crossing = crossings[model]
        if crossing is not None and crossing != minimax_k:
            svg.append(
                f'<circle cx="{x(crossing):.2f}" cy="{y(values[crossing]):.2f}" '
                f'r="4.3" stroke="{color}" stroke-width="2" fill="white"/>'
            )

    for column, (model, name, color, dash) in enumerate(STRATEGIES):
        card = 48 + column * 318
        svg.append(f'<rect x="{card}" y="451" width="306" height="82" rx="8" fill="#f1f5f9"/>')
        svg.append(
            f'<path d="M {card + 12} 470 h 26" stroke="{color}" stroke-width="2.8" '
            f'fill="none"{dash}/>'
        )
        svg.append(_text(card + 48, 475, name, "card-title"))
        crossing = crossings[model]
        threshold = "Порог недостижим" if crossing is None else f"Порог {crossing} ц"
        gap = _dollars(deviations[model][minimax_k], signed=True)
        svg.append(_text(card + 12, 495, threshold, "ticks"))
        svg.append(_text(card + 12, 515, f"На общем шаге {gap} USD", "ticks"))

    svg.append(_text(48, 559, "Уступка ограничена лимитом заявки, исходная комиссия 3 б.п.", "foot"))
    svg.append("</svg>")
    Path(path).write_text("\n".join(svg) + "\n", encoding="utf-8", newline="\n")
