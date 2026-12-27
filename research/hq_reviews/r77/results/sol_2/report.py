"""Материал для рукописи по наблюдавшимся состояниям М04."""

from fractions import Fraction
from html import escape

from analysis import BP, fixed, start_bp
from journal import MICRO, MODELS, REGIMES, START, START_DATE


def number(value, places=2):
    whole, _, part = fixed(Fraction(value), places).partition(".")
    sign = "-" if whole.startswith("-") else ""
    return sign + f"{abs(int(whole)):,}".replace(",", " ") + ("," + part if places else "")


def usd(micro, places=2):
    return number(Fraction(micro, MICRO), places)


def short(iso):
    return f"{iso[8:]}.{iso[5:7]}"


def percent(value, places=2):
    return number(Fraction(value) * 100, places) + "%"


def rows_for_manuscript(summary):
    for view in summary["views"]:
        for regime, group in view["regimes"].items():
            if view["key"] == "all_common" and regime == "2":
                continue
            if view["kind"] == "YEAR_TERMINAL":
                label = "Полный год"
            elif view["key"] == "all_common":
                label = "Общая дата девяти"
            elif regime == "2":
                label = "Общая дата режима и девяти"
            else:
                label = "Общая дата режима"
            yield label, regime, view["end_date"], view["transitions"], group


def section(summary):
    scopes = {"YEAR_TERMINAL": "год", "STOP_CLOSE": "STOP", "INTERMEDIATE": "срез"}
    states, comparisons, declines = [], [], []
    for label, regime, end, count, group in rows_for_manuscript(summary):
        caption = f"{regime}, {short(end)}"
        state_cells, depth_cells = [], []
        for book in group["books"].values():
            if book["status"] == "UNKNOWN":
                state_cells.append("UNKNOWN")
                depth_cells.append("UNKNOWN")
                continue
            state_cells.append(f"{usd(book['nav_micro'])} ({scopes[book['scope']]})")
            depth = book["drawdown"]
            pct = percent(Fraction(depth["depth_bp"]) / BP)
            if depth["trough_date"] is None:
                depth_cells.append(pct)
            else:
                elapsed = depth["post_trough_transitions"]
                suffix = f">{elapsed}" if depth["recovery_right_censored"] else str(elapsed)
                depth_cells.append(
                    f"{pct} ({short(depth['peak_date'])} → {short(depth['trough_date'])}), {suffix}"
                )
        states.append(f"| {label} | {regime} | {end} | {count} | " + " | ".join(state_cells) + " |")
        declines.append(f"| {caption} | " + " | ".join(depth_cells) + " |")
        for pair, comparison in group["pairs"].items():
            if comparison["status"] == "UNKNOWN":
                continue
            amounts = comparison["difference_micro"]
            bps = comparison["bp_from_start"]["net"]
            log = comparison["difference_log_bp"]["net"]
            comparisons.append(
                f"| {caption} | {pair} | " + " | ".join(usd(amount) for amount in amounts.values())
                + f" | {number(bps, 4)} | {number(log, 6)} |"
            )

    full_group = summary["views"][-1]["regimes"]["2"]
    a, b = full_group["books"]["H"], full_group["books"]["B"]
    gap = full_group["pairs"]["B-H"]
    total = gap["difference_micro"]
    log_gap = gap["difference_log_bp"]["net"]
    money_days = summary["full_daily_B_minus_H"]["money_micro"]
    log_days = summary["full_daily_B_minus_H"]["log_bp"]
    top = [
        f"| {item['date']} | {usd(item['net'])} | {number(start_bp(item['net']), 4)} |"
        for item in money_days["top"]
    ]
    peak, trough = b["drawdown"]["peak_date"], b["drawdown"]["trough_date"]
    return rf"""# Сопоставимые закрытия и просадки в годовом опыте М04

К концу периода {summary['year_start']} - {summary['year_end']} дошли {summary['complete_paths']} из {len(summary['paths'])} условных траекторий на данных разработки США. На {summary['stopped_paths']} путях с {summary['unfilled_required_sales_at_stops']} неисполненными обязательными продажами осталось последнее проверенное закрытие. Всего проверено {number(summary['observed_transitions'], 0)} дневных переходов по отдельным счетам. Каждый счет начинался с {usd(START, 0)} USD в дату {START_DATE}. Сопоставление на одном горизонте использует одно и то же закрытие для всех показанных политик. [Отчет М04](../../../m04/RESULT.md)

| Сопоставимый срез | Режим | Закрытие | Переходы | H, USD | B, USD | M, USD |
|---|---:|---|---:|---:|---:|---:|
{chr(10).join(states)}

«Срез» обозначает промежуточную оценку, STOP - проверенную оценку в день остановки, «год» - терминальный исход. Значение UNKNOWN у M на 30.12 обозначает отсутствующий терминальный исход. Суммы в таблицах округлены отдельно. На общей дате 01.04 порядок B > H > M наблюдается во всех трех режимах. На последнем общем закрытии режима 0 порядок B > M > H, режима 1 - M > B > H. Даты сравнения по режимам стали известны после опыта

## Из чего сложились различия

Для каждой пары X и Y с общей датой $T$ проверена рекурсия $V_t=V_{{t-1}}+P_t+E_t-C_t$, где $P_t$ - переоценка, $E_t$ - начисление прав, $C_t$ - комиссия. Выплата переводит признанное право в денежную форму. При одинаковой стартовой оценке

$$
V_X(T)-V_Y(T)
=\sum_{{t=1}}^T \big[(P_{{X,t}}-P_{{Y,t}})+(E_{{X,t}}-E_{{Y,t}})-(C_{{X,t}}-C_{{Y,t}})\big]
$$

Начальная база денежной разности в б.п. равна {usd(START, 0)} USD. Разность логарифмического роста равна $10^4\ln(V_X(T)/V_Y(T))$ и использует отношение конечных капиталов на данной дате. Дневные логарифмические вклады распределены по тем же компонентам внутри каждого счета одним коэффициентом даты $\ln(V_t/V_{{t-1}})/(V_t-V_{{t-1}})$ или $1/V_{{t-1}}$ при нулевом изменении. Итог каждой пары проверен до округления

| Режим и дата | Пара | Цены, USD | Начисления, USD | Комиссия со знаком, USD | Разность NAV, USD | Б.п. от старта | Разность логов, б.п. |
|---|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(comparisons)}

На двух завершенных путях режима 2 B выше H на {usd(total['net'], 6)} USD, или на {number(log_gap, 6)} логарифмических б.п. Переоценка добавила к разнице {usd(total['price'])} USD, начисления и комиссия уменьшили ее на {usd(-total['earned'])} и {usd(-total['fee_effect'], 6)} USD соответственно. Годовые сравнения B-M и H-M имеют статус UNKNOWN

| Три крупнейших по модулю дневных вклада B-H | USD со знаком | Б.п. от старта |
|---|---:|---:|
{chr(10).join(top)}

На этих датах весь разрыв дня связан с переоценкой. Их суммарный модуль {usd(money_days['top_absolute_sum'])} USD составляет {percent(money_days['top_share'], 4)} от {usd(money_days['absolute_sum'], 6)} USD суммы абсолютных дневных разностей. Для логарифмических вкладов лидируют те же три даты. Их доля в сумме модулей логарифмических разностей составляет {percent(log_days['top_share'], 4)}

## Просадка и восстановление

Максимальная просадка на каждом отрезке равна $\max_t(1 - V_t/\max_{{s\le t}} V_s)$, включая начальное закрытие. Первый минимум при равной глубине связывается с последней равной вершиной до него. Восстановление наступает на первом закрытии после минимума с NAV не ниже этой вершины. В таблице приведены глубина, даты вершины и минимума и число переходов после минимума. Запись >n означает, что за n наблюдавшихся переходов восстановления еще не было и срок цензурирован справа

| Режим и граница | H | B | M |
|---|---|---|---|
{chr(10).join(declines)}

![Закрытия H, B и M по трем режимам М04](trajectories.svg)

Рисунок показывает NAV в USD от общей стартовой отметки. Вертикали обозначают последние общие даты трех политик, крестики - остановки на проверенных закрытиях. В режиме 2 после 01.04 сохранены только H и B. За пределами завершенных или остановленных линий оценок нет

За год в режиме 2 H вырос на {usd(a['change_micro'])} USD от старта, B - на {usd(b['change_micro'])} USD. У B максимальная просадка {percent(Fraction(b['drawdown']['depth_bp']) / BP)} отсчитана от вершины {usd(b['drawdown']['peak_nav_micro'])} USD на {peak} до минимума {usd(b['drawdown']['trough_nav_micro'])} USD на {trough}. К концу года прошли {b['drawdown']['post_trough_transitions']} перехода после минимума без восстановления. Рост от старта и снижение от собственной вершины измеряют разные границы одной траектории

Для H и B годовые исходы покрывают {summary['annual_risk']['H']['observed_mass']} заданной массы, для M - {summary['annual_risk']['M']['observed_mass']}. Отсутствующие исходы связаны с отказами обязательных продаж и зависят от сценария и книги. Точечные оценки VaR95, ES95 и среднего логарифмического роста остаются UNKNOWN. Сопоставимые закрытия определяют порядок только на своих датах. Три режима относятся к одному периоду разработки. Результат ограничен условными закрытиями и сохраненными путями
"""


def figure(dates, books, summary):
    width, height = 1000, 796
    left, right, panel_height = 81, 974, 176
    dates_with_start = (START_DATE, *dates)
    index = {date: t for t, date in enumerate(dates_with_start)}
    shared_end = summary["views"][3]["end_date"]
    color = {"H": "#1556a5", "B": "#992f19", "M": "#236656"}
    dashes = {"H": "", "B": "7 3", "M": "2 4"}
    ticks = (90, 100, 110, 120)
    all_values = [day.nav for book in books.values() for day in book.closes]
    lower = min(85, min(all_values) // (5_000 * MICRO) * 5)
    upper = max(125, -(-max(all_values) // (5_000 * MICRO)) * 5)

    def x(date):
        return left + (right - left) * index[date] / len(dates)

    def label(px, py, value, css, anchor="start"):
        return f'<text x="{px:.2f}" y="{py:.2f}" class="{css}" text-anchor="{anchor}">{escape(value)}</text>'

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        'role="img" aria-labelledby="title description">',
        '<title id="title">Стоимость H, B и M по сохраненным закрытиям М04</title>',
        '<desc id="description">Три режима с общей шкалой NAV. H, B и M остановились '
        '1 сентября в режиме 0 и 3 августа в режиме 1. В режиме 2 M остановился 1 апреля, '
        'H и B завершили год 30 декабря</desc>',
        '<style>text{font-family:system-ui,sans-serif;fill:#223047}.title{font-size:23px;font-weight:650}'
        '.axis{font-size:13px}.note{font-size:14px}.key{font-size:15px;font-weight:650}'
        '.stop{font-size:13px;font-weight:650;paint-order:stroke;stroke-width:5px;stroke:#fff}</style>',
        f'<rect width="{width}" height="{height}" fill="#fff"/>',
        label(left, 31, "Стоимость H, B и M по сохраненным закрытиям М04", "title"),
        label(left, 54, f"Условные цены США, {short(START_DATE)}.{START_DATE[:4]} - {short(dates[-1])}.{dates[-1][:4]}", "note"),
    ]
    for pos, model in zip((left, left + 78, left + 156), MODELS, strict=True):
        dash = f' stroke-dasharray="{dashes[model]}"' if dashes[model] else ""
        svg.append(f'<path d="M{pos} 76 h28" stroke="{color[model]}" stroke-width="2.8"{dash}/>')
        svg.append(label(pos + 36, 81, model, "key"))
    svg.append('<path d="M329 71 l10 10 m0 -10 l-10 10" stroke="#4b5565" stroke-width="2"/>')
    svg.append(label(349, 81, "Остановка на последнем закрытии", "note"))
    svg.append(label(left - 9, 108, "тыс. USD", "axis", "end"))

    month_starts = [
        value for t, value in enumerate(dates_with_start)
        if t and value[:7] != dates_with_start[t - 1][:7] and 1 < int(value[5:7]) <= 12
    ]
    labels = (START_DATE, "2020-04-01", "2020-08-03", "2020-09-01", dates[-1])
    for panel, regime in enumerate(REGIMES):
        top = 120 + panel * 202
        bottom = top + panel_height
        mode_end = summary["views"][panel]["end_date"]
        cut = x(mode_end)

        def y(micro):
            return bottom - (bottom - top) * (micro / (1000 * MICRO) - lower) / (upper - lower)

        shade = "#eef4fb" if regime == "2" else "#f0f2f5"
        svg.append(f'<rect x="{cut:.2f}" y="{top}" width="{right - cut:.2f}" height="{panel_height}" fill="{shade}"/>')
        for t in month_starts:
            pos = x(t)
            svg.append(f'<path d="M{pos:.2f} {top} V{bottom}" stroke="#e1e7ef"/>')
        for tick in ticks:
            ypos = y(tick * 1_000 * MICRO)
            line = "#a3adba" if tick == 100 else "#d9e1eb"
            svg.append(f'<path d="M{left} {ypos:.2f} H{right}" stroke="{line}"/>')
            svg.append(label(left - 9, ypos + 4, str(tick), "axis", "end"))
        svg.append(f'<path d="M{left} {top} V{bottom} H{right}" stroke="#b3bfce" fill="none"/>')
        plot_marks = []
        for model in MODELS:
            book = books[regime, model]
            points = [f"{left},{y(START):.2f}", *(f"{x(day.date):.2f},{y(day.nav):.2f}" for day in book.closes)]
            dash = f' stroke-dasharray="{dashes[model]}"' if dashes[model] else ""
            svg.append(
                f'<polyline points="{" ".join(points)}" fill="none" stroke="{color[model]}" '
                f'stroke-width="2.2" stroke-linejoin="round"{dash}/>'
            )
            px, py = x(book.last.date), y(book.last.nav)
            if book.status == "STOP":
                plot_marks.append(
                    f'<path d="M{px - 4:.2f} {py - 4:.2f} l8 8 m0 -8 l-8 8" '
                    f'stroke="{color[model]}" stroke-width="2"/>'
                )
            else:
                plot_marks.append(
                    f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3.6" fill="#fff" '
                    f'stroke="{color[model]}" stroke-width="2"/>'
                )
        svg.append(f'<path d="M{cut:.2f} {top} V{bottom}" stroke="#606c80" stroke-dasharray="4 3"/>')
        svg.extend(plot_marks)
        svg.append(label(left + 8, top + 18, f"Режим {regime}", "key"))
        stopped = "M" if regime == "2" else "H, B, M"
        svg.append(label(cut + 9, top + 18, f"{short(mode_end)} STOP {stopped}", "stop"))
        if regime == "2":
            svg.append(label(right - 9, top + 18, "Дальше только H и B", "key", "end"))
        if panel == len(REGIMES) - 1:
            for t in labels:
                pos = x(t)
                svg.append(f'<path d="M{pos:.2f} {bottom} v5" stroke="#9caabd"/>')
                svg.append(label(pos, bottom + 23, short(t), "axis", "middle"))
    svg.append(label(left, height - 19, f"{short(shared_end)} - общая дата девяти путей, пустые отрезки цензурированы", "note"))
    return "\n".join([*svg, "</svg>", ""])
