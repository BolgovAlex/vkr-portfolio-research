"""Раздел главы и общая шкала для трех архивных стартов."""

from fractions import Fraction
from html import escape
from math import ceil, floor

from analysis import fixed
from inputs import YEARS


def display(value, places=2):
    if value is None:
        return "н/д"
    return fixed(Fraction(value), places).replace(".", ",")


def section(summary):
    yearly = []
    for year, pairs in summary["yearly"].items():
        for pair, row in pairs.items():
            first = f"| {year} | {pair} |"
            if row["status"] != "OK":
                yearly.append(f"{first} {row['status']} |  |  |  |  |  |")
                continue
            fields = (
                "mean_before_last_bp", "mean_last_day_bp", "mean_d_bp", "last_day_abs_share_pct",
                "largest_day_per_period_abs_share_pct", "top3_days_per_period_abs_share_pct",
            )
            yearly.append(first + " " + " | ".join(display(row[field]) for field in fields) + " |")

    flips = [
        f"| {row['start']} - {row['end']} | {row['pair']} | "
        f"{display(row['before_last_bp'], 4)} | {display(row['last_day_bp'], 4)} | {display(row['d_bp'], 4)} |"
        for row in summary["sign_changes"]
    ]
    if not flips:
        flips = ["| Нет установленных случаев |  |  |  |  |"]

    ranked = summary["two_largest_B_minus_M_last_day_shifts"]
    two_shifts = []
    for row in ranked:
        data = row["pairs"]
        bm = data["B-M"]
        two_shifts.append(
            f"| {row['start']} - {row['end']} | {display(bm['before_last_bp'], 4)} | "
            f"{display(data['B-H']['last_day_bp'], 4)} | {display(data['H-M']['last_day_bp'], 4)} | "
            f"{display(bm['last_day_bp'], 4)} | {display(bm['d_bp'], 4)} |"
        )
    if ranked:
        first, second = ranked
        a, b = first["pairs"], second["pairs"]
        witness = (
            f"На {first['end']} сдвиг {display(a['B-M']['last_day_bp'], 4)} б.п. складывается "
            f"из двух отрицательных вкладов. На {second['end']} положительный вклад H-M "
            f"{display(b['H-M']['last_day_bp'], 4)} б.п. частично гасит отрицательный вклад B-H "
            f"{display(b['B-H']['last_day_bp'], 4)} б.п. В обоих интервалах знак B-M сохраняется"
        )
    else:
        two_shifts = ["| UNKNOWN |  |  |  |  |  |"]
        witness = "Ранжирование по всем заданным интервалам остается UNKNOWN при неполном наборе"

    bm_rows = [summary["yearly"][year]["B-M"] for year in YEARS]
    if all(row["status"] == "OK" for row in bm_rows):
        shares = [Fraction(row["last_day_abs_share_pct"]) for row in bm_rows if row["last_day_abs_share_pct"] is not None]
        if shares:
            concentration = (
                f"В B-M последнее закрытие составляет от {display(min(shares))}% до {display(max(shares))}% "
                "суммы модулей по всем учтенным переходам одного старта"
            )
        else:
            concentration = "Сумма модулей B-M равна нулю во всех трех стартах"
        same_sign = all(
            Fraction(row["mean_before_last_bp"]) * Fraction(row["mean_d_bp"]) > 0
            for row in bm_rows
        )
        if same_sign:
            concentration += ". Знак среднего B-M совпадает до и после учета последнего закрытия во всех трех стартах"
    else:
        concentration = "Для неполных стартов объединенная доля не определена"
    zero = sum(row.get("sign_full") == 0 for row in summary["intervals"])
    changes_bm = sum(row["pair"] == "B-M" for row in summary["sign_changes"])
    all_counts = summary["pair_interval_status_counts"]

    return rf"""# Вклад дат исполнения в разность результатов между политиками

Насколько разность B-M зависит от закрытия с очередным исполнением? Сравниваем Келли с бустингом B, исторического Келли H и Марковица с историей M на трех отдельных стартах разработки США 2019, 2020 и 2021 годов в архивной реализации R70. Берем {summary['periods_total']} полных интервала между закрытиями с исполнениями и {summary['dates_with_exact_pair_identity']} общих дневных перехода. Оценка на левой границе уже включает исполнение этой даты. Вклад дня относится к интервалу строго после начала и по правую границу включительно. Начальная покупка и декабрьский хвост исключены из этого сравнения

## Разложение по датам

Пусть $V_0,V_1$ - положительные оценки одного счета на границах интервала, а $\Delta V_t$ - изменение его NAV между соседними закрытиями в USD. Один коэффициент для всех дней данного счета в интервале задан как

$$
k(V_0,V_1)=
\begin{{cases}}
\ln(V_1/V_0)/(V_1-V_0), & V_1\ne V_0\\
1/V_0, & V_1=V_0
\end{{cases}}
$$

Для пары X-Y дневной вклад $a_t=10^4(k_X\Delta V_{{X,t}}-k_Y\Delta V_{{Y,t}})$ выражен в логарифмических б.п. Сумма изменений NAV равна $V_1-V_0$. Поэтому $\sum_t a_t=d=10^4\ln[(V_{{X,1}}/V_{{X,0}})/(V_{{Y,1}}/V_{{Y,0}})]$. На каждой дате общий вклад B-M равен сумме вкладов B-H и H-M, поскольку вклад H входит с противоположными знаками. Равенство проверено до округления. Коэффициент рассчитан по обеим уже наблюдавшимся границам и остается тем же при сложении вкладов всех дней до последнего

Для последнего закрытия считаем $|a_{{end}}|/\sum_t|a_t|$, для одного и трех крупнейших дней - соответствующие суммы модулей в числителе. При объединении за год складываем числители и знаменатели по 11 интервалам. Нулевая $d$ сохраняет интервал, даже если его дневные вклады взаимно погашаются. При нулевой сумме модулей доля не определена. В архивном расчете нулевых $d$ среди доступных парных интервалов {zero}. Статусы {all_counts['OK']} OK, {all_counts['STOP']} STOP и {all_counts['UNKNOWN']} UNKNOWN

| Старт | Пара | Среднее до последнего дня, б.п. | Средний вклад последнего дня, б.п. | Среднее d, б.п. | Последний день, % модулей | Крупнейший день, % модулей | Три крупнейших дня, % модулей |
|---|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(yearly)}

{concentration}. На графике пустая точка - сумма вкладов до последнего закрытия, заполненная - полный интервал. Соединяющий отрезок показывает вклад последнего закрытия. Нулевая горизонталь обозначает отсутствие парной разности. Подпись года показывает долю последнего закрытия в общей сумме модулей B-M

![Архив R70. Вклад последнего закрытия по 11 интервалам каждого старта](boundaries.svg)

## Когда последний день меняет знак

В таблице все {len(summary['sign_changes'])} случаев различия знака на {all_counts['OK']} доступных парных интервалах, из них {changes_bm} у B-M. Значения даны в логарифмических б.п.

| Интервал | Пара | До последнего дня | Последний день | Полный d |
|---|---|---:|---:|---:|
{chr(10).join(flips)}

Два крупнейших по модулю сдвига от последнего закрытия в B-M разложены на вклады B-H и H-M, в логарифмических б.п.

| Интервал | B-M до последнего дня | B-H, последний день | H-M, последний день | B-M, последний день | Полный B-M |
|---|---:|---:|---:|---:|---:|
{chr(10).join(two_shifts)}

{witness}. Вклад дня включает все изменения стоимости между двумя закрытиями и относится к счету в целом. Причинная оценка отдельной сделки остается за пределами этого разложения. Три старта и 33 интервала образуют наблюдения разработки, причем интервалы внутри года связаны состоянием счета. Архивная ставка составляет {summary['archived_fee_bp_per_side']} б.п. на сторону, результат при 10 б.п. остается UNKNOWN
"""


def figure(summary):
    width, height = 1140, 532
    left, right, top, bottom = 78, 1117, 151, 443
    panels = {year: [row for row in summary["intervals"] if row["year"] == year and row["pair"] == "B-M"] for year in YEARS}
    points = [
        float(item[field])
        for rows in panels.values()
        for item in rows if item["status"] == "OK"
        for field in ("before_last_bp", "d_bp")
    ]
    low = 100 * min(-1, floor(min(points, default=0) / 100))
    high = 100 * max(1, ceil(max(points, default=0) / 100))
    span = (right - left - 36) / len(YEARS)

    def y(value):
        return bottom - (bottom - top) * (value - low) / (high - low)

    def label(x, ypos, text, style, anchor="start"):
        return f'<text x="{x:.2f}" y="{ypos:.2f}" class="{style}" text-anchor="{anchor}">{escape(text)}</text>'

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Вклад последнего закрытия в B-M</title>',
        '<desc id="description">По 11 архивных интервалов в каждом старте. Отрезок от пустой до заполненной точки показывает вклад последнего дня. Нулевая линия разделяет положительный и отрицательный эффект.</desc>',
        '<style>text{font-family:system-ui,sans-serif;fill:#223347}.title{font-size:23px;font-weight:650}'
        '.axis{font-size:13px}.note{font-size:14px}.key{font-size:16px;font-weight:650}</style>',
        f'<rect width="{width}" height="{height}" fill="#fff"/>',
        label(left, 31, "Вклад последнего закрытия в B-M", "title"),
        label(left, 56, "Архив R70, старты США 2019-2021, 11 полных интервалов на старт", "note"),
        '<circle cx="82" cy="82" r="4" fill="white" stroke="#51677f" stroke-width="1.7"/>',
        label(94, 87, "До последнего закрытия", "note"),
        '<circle cx="300" cy="82" r="4" fill="#144f97" stroke="#144f97" stroke-width="1.7"/>',
        label(312, 87, "Полный интервал", "note"),
        '<path d="M470 82 h25" stroke="#a13d1f" stroke-width="2.7"/>',
        label(502, 87, "Смена знака", "note"),
        label(left - 8, top - 8, "б.п.", "axis", "end"),
    ]
    for tick in range(low, high + 1, 100):
        pos = y(tick)
        svg.append(label(left - 8, pos + 4, str(tick), "axis", "end"))

    for index, (year, rows) in enumerate(panels.items()):
        x0 = left + index * (span + 18)
        pooled = summary["yearly"][year]["B-M"].get("last_day_abs_share_pct")
        caption = "доля последнего дня " + (display(pooled) + "%" if pooled is not None else "н/д")
        svg.append(label(x0, 122, year, "key"))
        svg.append(label(x0 + span, 122, caption, "axis", "end"))
        for tick in range(low, high + 1, 100):
            pos = y(tick)
            shade = "#67778b" if tick == 0 else "#dce4ec"
            svg.append(f'<path d="M{x0:.2f} {pos:.2f} h{span:.2f}" stroke="{shade}"/>')

        used = {row["period"]: row for row in rows}
        for n in range(1, 12):
            xpos = x0 + (n - 0.5) * span / 11
            svg.append(label(xpos, bottom + 21, str(n), "axis", "middle"))
            row = used.get(n)
            if row is None or row["status"] != "OK":
                continue
            prev, full = y(float(row["before_last_bp"])), y(float(row["d_bp"]))
            shade = "#a13d1f" if row["sign_differs"] else "#8da9c5"
            svg.append(f'<path d="M{xpos:.2f} {prev:.2f} V{full:.2f}" stroke="{shade}" stroke-width="2.5"/>')
            svg.append(f'<circle cx="{xpos:.2f}" cy="{prev:.2f}" r="3.9" fill="#fff" stroke="#51677f" stroke-width="1.4"/>')
            svg.append(f'<circle cx="{xpos:.2f}" cy="{full:.2f}" r="3.9" fill="#144f97" stroke="#fff" stroke-width="0.9"/>')
    svg.extend([
        label(right, bottom + 42, "Номер интервала", "axis", "end"),
        label(left, height - 19, "Ноль обозначает равенство вкладов двух политик, доли рассчитаны от суммы модулей", "note"),
        "</svg>",
        "",
    ])
    return "\n".join(svg)
