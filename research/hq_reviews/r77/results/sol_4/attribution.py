"""Разложение движения сохраненной цены для обязательных продаж R77"""

from fractions import Fraction
from html import escape
from math import ceil


BP = 10_000


def attribute(row):
    """Сначала движение номиналов, затем отношение режимов и округление"""
    nominal_mark = row["nominal_mark_cents"]
    nominal_close = row["nominal_close_cents"]
    mark = row["mark_cents"]
    close = row["close_cents"]
    limit = row["limit_cents"]
    signal_scale = Fraction(row["signal_scale"])
    execution_scale = Fraction(row["execution_scale"])
    if min(nominal_mark, nominal_close, mark, close, limit, signal_scale, execution_scale) <= 0:
        raise ValueError("Цены и множители должны быть положительными")
    if mark != round(nominal_mark * signal_scale) or close != round(nominal_close * execution_scale):
        raise ValueError("Сохраненные цены расходятся с округлением проекции")

    nominal_ratio = Fraction(nominal_close, nominal_mark)
    scale_ratio = execution_scale / signal_scale
    unrounded_ratio = nominal_ratio * scale_ratio
    conditional_ratio = Fraction(close, mark)
    limit_ratio = Fraction(limit, mark)
    return {
        "nominal_move_bp": str(BP * (nominal_ratio - 1)),
        "mode_move_bp": str(BP * nominal_ratio * (scale_ratio - 1)),
        "rounding_bp": str(BP * (conditional_ratio - unrounded_ratio)),
        "conditional_move_bp": str(BP * (conditional_ratio - 1)),
        "relative_limit_bp": str(BP * (limit_ratio - 1)),
        "limit_gap_bp": str(BP * (limit_ratio - conditional_ratio)),
        "ticks_below_limit": limit - close,
        "scale_ratio": str(scale_ratio),
        "nominal_below_relative_limit": nominal_ratio < limit_ratio,
        "unrounded_below_relative_limit": unrounded_ratio < limit_ratio,
    }


def chart_ticks(values):
    low = min([0, *values])
    high = max([0, *values])
    magnitude = 1
    while high - low > 60 * magnitude:
        magnitude *= 10
    step = next(magnitude * unit for unit in (1, 2, 5, 10) if high - low <= 6 * magnitude * unit)
    start = low // step * step
    end = max(start + step, ceil(high / step) * step)
    return range(start, end + step, step)


def signed_bp(value):
    return f"{value:+.3f}".replace(".", ",")


def price_chart(unique_rows):
    """Рисует один ряд для каждой подтвержденной пары дат и выпуска в режиме"""
    ordered = sorted(unique_rows, key=lambda row: (row["regime"], row["signal"], row["date"], row["security_id"]))
    points = []
    for row in ordered:
        nominal = Fraction(row["nominal_move_bp"])
        unrounded = nominal + Fraction(row["mode_move_bp"])
        close = Fraction(row["conditional_move_bp"])
        limit = Fraction(row["relative_limit_bp"])
        points.append((row, nominal, unrounded, close, limit))

    ticks = chart_ticks([point for _, *prices in points for point in prices])
    low, high = ticks[0], ticks[-1]
    plot_left, plot_right = 320, 910
    plot_top, row_height = 152, 49
    bottom = plot_top + len(points) * row_height
    width, height = 1090, bottom + 77

    def x(value):
        return f"{plot_left + Fraction((value - low) * (plot_right - plot_left), high - low):.2f}"

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Движение цен при отказе обязательных продаж</title>',
        '<desc id="description">Номинальное движение, вклад режима, условное закрытие и лимит в б.п. '
        'от сигнальной отметки. США, М04, период 31.12.2019-30.12.2020. '
        'Закрытия с отказом входят в журнал, остаток года для этих путей цензурирован.</desc>',
        '<style>',
        'text { font: 13px sans-serif; fill: #182636; }',
        '.heading { font-size: 24px; font-weight: bold; }',
        '.subtle { fill: #526478; }',
        '.issue { font-weight: bold; }',
        '.grid { stroke: #dee6ed; } .zero { stroke: #9fafbe; }',
        '.link { stroke: #7d8c99; stroke-width: 1; }',
        '.nominal { stroke: #286994; stroke-width: 6; }',
        '.scenario { stroke: #bc620c; stroke-width: 6; }',
        '.limit { stroke: #a92348; stroke-width: 2; stroke-dasharray: 4 2; }',
        '.close { fill: #192b3c; stroke: #fff; stroke-width: 1.1; }',
        '</style>',
        f'<rect width="{width}" height="{height}" fill="#fff"/>',
        '<text x="24" y="34" class="heading">Движение цен при отказе обязательных продаж</text>',
        f'<text x="24" y="57" class="subtle">США, М04, 31.12.2019-30.12.2020. Число ценовых ключей - {len(points)}</text>',
        '<line x1="24" x2="43" y1="86" y2="86" class="nominal"/>',
        '<text x="51" y="90">Номинальное движение</text>',
        '<line x1="270" x2="289" y1="86" y2="86" class="scenario"/>',
        '<text x="297" y="90">Приращение режима</text>',
        '<circle cx="510" cy="86" r="5" class="close"/>',
        '<text x="524" y="90">Условное закрытие</text>',
        '<line x1="738" x2="738" y1="76" y2="95" class="limit"/>',
        '<text x="750" y="90">Лимит продажи</text>',
        '<text x="24" y="133" class="subtle">Режим / выпуск. Сигнал и закрытие</text>',
        '<text x="1067" y="133" text-anchor="end" class="subtle">Округление, б.п.</text>',
    ]
    for index in range(len(points)):
        if index % 2 == 0:
            y = plot_top + index * row_height
            svg.append(f'<rect x="14" y="{y}" width="1062" height="{row_height}" fill="#f5f8fb"/>')
    for tick in ticks:
        position = x(tick)
        line_class = "zero" if tick == 0 else "grid"
        svg.extend((
            f'<line x1="{position}" x2="{position}" y1="{plot_top}" y2="{bottom}" class="{line_class}"/>',
            f'<text x="{position}" y="143" text-anchor="middle" class="subtle">{tick}</text>',
        ))

    for index, (row, nominal, unrounded, close, limit) in enumerate(points):
        y = plot_top + index * row_height + row_height // 2
        regime = escape(str(row["regime"]))
        issue = escape(row["security_id"])
        signal, date, models = escape(row["signal"]), escape(row["date"]), escape(row["models"])
        rounding = signed_bp(Fraction(row["rounding_bp"]))
        svg.extend((
            '<g class="price-row">',
            f'<title>Режим {regime}, {issue}, {date}, политики {models}. '
            f'Номинальное движение {signed_bp(nominal)}, режим {signed_bp(unrounded - nominal)}, '
            f'округление {rounding}, закрытие {signed_bp(close)}, лимит {signed_bp(limit)} б.п.</title>',
            f'<text x="24" y="{y - 2}" class="issue">{regime} / {issue}</text>',
            f'<text x="24" y="{y + 15}" class="subtle">{signal} / {date}, {models}</text>',
            f'<line x1="{x(0)}" x2="{x(nominal)}" y1="{y - 5}" y2="{y - 5}" class="nominal"/>',
            f'<line x1="{x(nominal)}" x2="{x(nominal)}" y1="{y - 5}" y2="{y + 6}" class="link"/>',
            f'<line x1="{x(nominal)}" x2="{x(unrounded)}" y1="{y + 6}" y2="{y + 6}" class="scenario"/>',
            f'<line x1="{x(limit)}" x2="{x(limit)}" y1="{y - 16}" y2="{y + 17}" class="limit"/>',
            f'<circle cx="{x(close)}" cy="{y + 6}" r="4.7" class="close"/>',
            f'<text x="1067" y="{y + 3}" text-anchor="end">{rounding}</text>',
            '</g>',
        ))
    svg.extend((
        f'<text x="{(plot_left + plot_right) // 2}" y="{bottom + 24}" text-anchor="middle" class="subtle">'
        'Движение цены, б.п. от отметки сигнала</text>',
        f'<text x="24" y="{bottom + 54}" class="subtle">'
        'Закрытие с отказом входит в журнал. Оставшаяся часть года для остановленного пути цензурирована</text>',
        '</svg>',
    ))
    return "\n".join(svg) + "\n"
