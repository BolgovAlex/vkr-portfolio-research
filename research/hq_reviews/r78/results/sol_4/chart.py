"""Рисунок чувствительности B−M по трем архивным стартам."""

from collections.abc import Mapping, Sequence
from fractions import Fraction
from html import escape
from math import ceil, floor
from typing import Any


START_CAPITAL = 100_000
PLOT_WIDTH = 330
PLOT_LEFT = 122
GAP = 24
UPPER_TOP, UPPER_HEIGHT = 170, 192
LOWER_TOP, LOWER_HEIGHT = 463, 168


def tick_values(low: Fraction, high: Fraction) -> list[Fraction]:
    raw_step = (high - low) / 4 if high > low else Fraction(1, 4)
    decade = Fraction(1)
    while raw_step < decade:
        decade /= 10
    while raw_step >= 10 * decade:
        decade *= 10
    step = next(decade * factor for factor in (1, 2, Fraction(5, 2), 5, 10) if decade * factor >= raw_step)
    first = floor(low / step)
    last = max(ceil(high / step), first + 1)
    return [step * i for i in range(first, last + 1)]


def number(value: Fraction, places: int = 2) -> str:
    whole, _, decimals = f"{value:,.{places}f}".partition(".")
    decimals = decimals.rstrip("0")
    return whole.replace(",", " ") + (f",{decimals}" if decimals else "")


def position(value: Fraction, low: Fraction, high: Fraction, origin: int, length: int) -> Fraction:
    return origin + length * (value - low) / (high - low)


def line(x1: Fraction | int, y1: Fraction | int, x2: Fraction | int, y2: Fraction | int, css: str) -> str:
    return f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" class="{css}"/>'


def panel_grid(
    left: int,
    top: int,
    height: int,
    x_ticks: Sequence[Fraction],
    y_ticks: Sequence[Fraction],
    first: bool,
    last: bool,
) -> list[str]:
    right, bottom = left + PLOT_WIDTH, top + height
    elements = [f'<rect x="{left}" y="{top}" width="{PLOT_WIDTH}" height="{height}" class="plot"/>']
    for tick in x_ticks:
        x = position(tick, x_ticks[0], x_ticks[-1], left, PLOT_WIDTH)
        elements.append(line(x, top, x, bottom, "grid"))
        anchor = "start" if tick == x_ticks[0] else "end" if tick == x_ticks[-1] else "middle"
        elements.append(f'<text x="{x:.2f}" y="{bottom + 20}" class="axis" text-anchor="{anchor}">{number(tick)}</text>')
    for tick in y_ticks:
        y = position(tick, y_ticks[0], y_ticks[-1], bottom, -height)
        elements.append(line(left, y, right, y, "zero" if not tick else "grid"))
        if first:
            elements.append(f'<text x="{left - 12}" y="{y + 4:.2f}" class="axis" text-anchor="end">{number(tick)}</text>')
        if last:
            percent = number(tick * 100 / START_CAPITAL)
            elements.append(f'<text x="{right + 12}" y="{y + 4:.2f}" class="axis">{percent}</text>')
    return elements


def series(
    points: Sequence[Mapping[str, Any]],
    axis: tuple[int, int, int],
    cap_max: Fraction,
    y_ticks: Sequence[Fraction],
    fields: Sequence[tuple[str, str]],
) -> list[str]:
    left, top, height = axis
    bottom = top + height
    elements = []
    for field, css in fields:
        coordinates = []
        series_points = [(point["cap_bp"], point[field]) for point in points]
        series_points.append((cap_max, points[-1][field]))
        for cap, value in series_points:
            x = position(cap, Fraction(0), cap_max, left, PLOT_WIDTH)
            y = position(value, y_ticks[0], y_ticks[-1], bottom, -height)
            coordinates.append(f"{x:.2f},{y:.2f}")
        elements.append(f'<polyline points="{" ".join(coordinates)}" class="{css}"/>')
    return elements


def reference_marks(panel: Mapping[str, Any], left: int, cap_max: Fraction, y_ticks: Sequence[Fraction]) -> list[str]:
    bottom = UPPER_TOP + UPPER_HEIGHT
    common_cap = panel["uniform_max_cap_bp"]
    common_x = position(common_cap, Fraction(0), cap_max, left, PLOT_WIDTH)
    elements = [f'<g data-uniform-max-cap-bp="{common_cap}">', line(common_x, UPPER_TOP, common_x, bottom, "common"), '</g>']
    first_cap = panel["first_cap_bp"]
    if first_cap is not None:
        x = position(first_cap, Fraction(0), cap_max, left, PLOT_WIDTH)
        y = position(Fraction(0), y_ticks[0], y_ticks[-1], bottom, -UPPER_HEIGHT)
        elements.extend((
            f'<g data-first-cap-bp="{first_cap}">',
            line(x, UPPER_TOP, x, bottom, "crossing"),
            f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4.7" class="root"/>',
            '</g>',
        ))
    return elements


def price_chart(panels: Sequence[Mapping[str, Any]]) -> str:
    """Строит SVG по уже рассчитанным вершинам кусочно-линейных функций."""
    ordered = sorted(panels, key=lambda panel: panel["year"])
    points = [point for panel in ordered for point in panel["points"]]
    x_ticks = tick_values(Fraction(0), max(point["cap_bp"] for point in points))
    y_delta = tick_values(
        min(Fraction(0), min(point["lower_usd"] for point in points)),
        max(Fraction(0), max(point["upper_usd"] for point in points)),
    )
    y_cost = tick_values(Fraction(0), max(max(point["cost_b_usd"], point["cost_m_usd"]) for point in points))
    plots_right = PLOT_LEFT + len(ordered) * (PLOT_WIDTH + GAP) - GAP
    width = max(1050, plots_right + 124)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="741" viewBox="0 0 {width} 741" '
        'font-family="Arial, Helvetica, sans-serif" font-size="14" role="img" xml:lang="ru" '
        'aria-labelledby="title description">',
        '<title id="title">Разность B−M при сдвиге цен исполнения</title>',
        '<desc id="description">Три отдельные годовые оценки прежней версии R70 за период 31.12.2018-31.12.2021. '
        'Верхний ряд показывает допустимые границы разности конечного капитала в долларах и процентах от стартового '
        'капитала. Нулевая линия соответствует равному конечному капиталу. Нижний ряд показывает расходы B и M '
        'для набора сдвигов, достигающего указанной границы. Потолок выражен в базисных пунктах от архивной цены исполнения. '
        'Расчет использует сохраненные объемы исполненных заявок.</desc>',
        '<style>',
        'text { fill: #192735; }',
        '.title { font-size: 28px; font-weight: 700; } .section { font-size: 18px; font-weight: 700; }',
        '.year { font-size: 19px; font-weight: 700; } .axis { font-size: 13px; fill: #40556a; }',
        '.note { font-size: 13px; fill: #40556a; }',
        '.plot { fill: #f7f9fc; } .grid { stroke: #dce5ee; } .zero { stroke: #637589; stroke-width: 1.4; }',
        'polyline { fill: none; stroke-linejoin: round; stroke-linecap: round; }',
        '.lower { stroke: #1d5e87; stroke-width: 2.6; } .upper { stroke: #187663; stroke-width: 2.6; stroke-dasharray: 6 3; }',
        '.cost-b { stroke: #1d5e87; stroke-width: 2.6; } .cost-m { stroke: #a5530c; stroke-width: 2.6; stroke-dasharray: 6 3; }',
        '.crossing { stroke: #9c2a4b; stroke-dasharray: 4 3; stroke-width: 1.35; }',
        '.root { fill: #9c2a4b; stroke: #fff; stroke-width: 1.2; }',
        '.common { stroke: #637589; stroke-dasharray: 1 4; stroke-linecap: round; stroke-width: 1.6; }',
        '</style>',
        f'<rect width="{width}" height="741" fill="#fff"/>',
        '<text x="28" y="41" class="title">Разность B−M при сдвиге цен исполнения</text>',
        '<text x="28" y="67" class="note">Прежняя версия R70, три старта по 100 000 USD, 31.12.2018-31.12.2021</text>',
        line(28, 99, 55, 99, "lower"), '<text x="63" y="104">Нижняя граница</text>',
        line(226, 99, 253, 99, "upper"), '<text x="261" y="104">Верхняя граница</text>',
        line(432, 99, 459, 99, "crossing"), '<text x="467" y="104">Первое касание нуля</text>',
        line(674, 99, 701, 99, "common"), '<text x="709" y="104">Предел единого сдвига</text>',
        '<text x="110" y="152" class="axis" text-anchor="end">USD</text>',
        f'<text x="{plots_right + 12}" y="152" class="axis">% от старта</text>',
        '<text x="28" y="424" class="section">Прямые расходы при проверке устойчивости знака</text>',
        line(679, 419, 706, 419, "cost-b"), '<text x="714" y="424">Келли с бустингом (B)</text>',
        line(916, 419, 943, 419, "cost-m"), '<text x="951" y="424">Марковиц (M)</text>',
        '<text x="110" y="448" class="axis" text-anchor="end">USD</text>',
        f'<text x="{plots_right + 12}" y="448" class="axis">% от старта</text>',
    ]
    for index, panel in enumerate(ordered):
        left = PLOT_LEFT + index * (PLOT_WIDTH + GAP)
        right = left + PLOT_WIDTH
        year = escape(str(panel["year"]))
        first_cap = panel["first_cap_bp"]
        boundary = panel["boundary"]
        if boundary is None:
            threshold, cost_label = "Равенство на старте", "Исходная разность 0"
        else:
            threshold = "Знак сохраняется" if first_cap is None else f"Касание {number(first_cap, 4)} б.п."
            cost_label = {"lower": "На нижней границе", "upper": "На верхней границе"}[boundary]
        svg.extend((
            f'<g data-year="{year}">',
            f'<text x="{left}" y="152" class="year">{year}</text>',
            f'<text x="{right}" y="140" class="note" text-anchor="end">{threshold}</text>',
            f'<text x="{right}" y="158" class="note" text-anchor="end">'
            f'Единый сдвиг до {number(panel["uniform_max_cap_bp"], 4)} б.п.</text>',
        ))
        first, last = index == 0, index == len(ordered) - 1
        svg.extend(panel_grid(left, UPPER_TOP, UPPER_HEIGHT, x_ticks, y_delta, first, last))
        svg.extend(series(panel["points"], (left, UPPER_TOP, UPPER_HEIGHT), x_ticks[-1], y_delta,
                          (("lower_usd", "lower"), ("upper_usd", "upper"))))
        svg.extend(reference_marks(panel, left, x_ticks[-1], y_delta))
        svg.append(f'<text x="{left + PLOT_WIDTH // 2}" y="448" class="note" text-anchor="middle">{cost_label}</text>')
        svg.extend(panel_grid(left, LOWER_TOP, LOWER_HEIGHT, x_ticks, y_cost, first, last))
        svg.extend(series(panel["points"], (left, LOWER_TOP, LOWER_HEIGHT), x_ticks[-1], y_cost,
                          (("cost_b_usd", "cost-b"), ("cost_m_usd", "cost-m"))))
        svg.append('</g>')
    middle = (PLOT_LEFT + plots_right) // 2
    svg.extend((
        f'<text x="{middle}" y="682" class="axis" text-anchor="middle">Потолок сдвига, б.п. от архивной цены исполнения</text>',
        '<text x="28" y="710" class="note">Ноль в верхнем ряду соответствует равному конечному капиталу B и M. '
        'После насыщения лимитов границы и расходы постоянны</text>',
        '</svg>',
    ))
    return "\n".join(svg) + "\n"
