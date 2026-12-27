"""Воспроизводимые таблицы и рисунок для рукописи."""

from fractions import Fraction
from html import escape

from adapter import BP, MICRO, NAV_DATES, START_NAV, fixed


def usd(value):
    magnitude, micro = divmod(abs(value), MICRO)
    tail = f",{micro:06d}".rstrip("0") if micro else ""
    sign = "-" if value < 0 else ""
    return sign + f"{magnitude:,}".replace(",", " ") + tail


def percent(fraction, places=4):
    return fixed(fraction * 100, places).replace(".", ",") + "%"


def section(results, zero, neutral, risk):
    a, b = results
    money_lines = []
    legs = []
    for label, result in zip(("A", "B"), results):
        logs = result["log_contribution_bp"]
        money_lines.append(
            f"| {label} | {usd(result['price_micro'])} | {usd(result['earned_micro'])} | "
            f"{usd(-result['cost_micro'])} | {logs['price']} | {logs['earned']} | {logs['cost']} |"
        )
        for field, leg_label in (("fall", "падение"), ("rebound_observed", "наблюдаемый отыгрыш")):
            leg = result["episode"][field]
            cells = [
                f"{usd(amount)} / {percent(Fraction(fraction))}"
                for amount, fraction in zip(leg["signed_micro"].values(), leg["fraction_of_peak"].values())
            ]
            legs.append(
                f"| {label}, {leg_label} | {leg['from_date']} → {leg['to_date']} | "
                + " | ".join(cells) + " |"
            )
    supported = [row for row in risk if row["case"] == "full"]
    partial = [row for row in risk if row["case"] == "missing_regime_2"]

    return rf"""# Глубина просадки и восстановление при одинаковой конечной стоимости

Насколько по-разному может меняться стоимость портфеля внутри года при одном и том же убытке на конец года? Рассмотрим два вымышленных ряда A и B для режимов 0 и 1 одной политики H. На шкале с {NAV_DATES[0]} по {NAV_DATES[-1]} одинаковые дневные тройки денежных изменений расставлены в разном порядке. В каждом ряду {len(NAV_DATES) - 1} перехода со стартовой стоимостью {usd(START_NAV)} USD. Календарь задает даты, все суммы вымышлены

Пусть $V_t$ - стоимость на закрытии, $P_t$ - изменение стоимости за счет цен, $E_t$ - начисленные права, $C_t$ - списанная комиссия. Денежное равенство $V_t=V_{{t-1}}+P_t+E_t-C_t$ проверяется на каждом переходе. Выплата переводит начисленное право в кассу и дает нулевой повторный вклад в стоимость

При $V_{{t-1}},V_t>0$ общий коэффициент даты равен

$$
k_t=\int_0^1 \frac{{du}}{{V_{{t-1}}+u\Delta_t}},
\qquad \Delta_t=P_t+E_t-C_t
$$

Для $\Delta_t\ne0$ это $\ln(V_t/V_{{t-1}})/\Delta_t$, а для $\Delta_t=0$ это $1/V_{{t-1}}$. Поэтому на положительном пути

$$
\ln(V_T/V_0)=\sum_{{t=1}}^T \ln(V_t/V_{{t-1}})
=\sum_{{t=1}}^T k_tP_t+\sum_{{t=1}}^T k_tE_t-\sum_{{t=1}}^T k_tC_t
$$

В ряду A {neutral['date']} цена дала {neutral['price_usd']} USD, права дали {neutral['earned_usd']} USD, комиссия составила {neutral['cost_usd']} USD. NAV остался {neutral['nav_usd']} USD. Логарифмические вклады составили {neutral['log_price_bp']}, {neutral['log_earned_bp']} и {neutral['log_fee_effect_bp']} б.п. Сумма равна нулю до округления. Для проверки равенства в программе логарифмические уровни вычисляются с Decimal от 70 знаков, а соседние разности и их распределение хранятся точными дробями от этих уровней. В таблицах вклады округлены по отдельности

| Ряд | Цены, USD | Начисления, USD | Комиссия со знаком, USD | Цены, лог. б.п. | Начисления, лог. б.п. | Комиссия, лог. б.п. |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(money_lines)}

В обоих рядах конечная стоимость {usd(a['terminal_micro'])} USD, потеря от старта {usd(START_NAV - a['terminal_micro'])} USD ({percent(Fraction(START_NAV - a['terminal_micro'], START_NAV), 2)}), логарифмический рост {a['log_bp']} б.п. Логарифмические вклады различаются из-за изменения базы каждой даты. Если капитал хотя бы раз стал равен нулю, годовой логарифм как сумма конечных дневных логарифмов не определен. Это видно в отдельном ряду с нулем {zero['first_zero_nav_date']}, конечной стоимостью {usd(zero['terminal_micro'])} USD и просадкой {percent(Fraction(zero['max_drawdown_bp']) / BP, 2)}

![Два вымышленных ряда NAV на общей шкале](figure.svg)

Максимальная просадка измеряет наибольшее относительное снижение от текущего максимума с учетом стартовой оценки. При равной глубине берем первый минимум, перед ним - последнюю дату равной вершины. В A вершина {usd(a['episode']['peak_nav_micro'])} USD на {a['peak_date']}, минимум {usd(a['episode']['trough_nav_micro'])} USD на {a['trough_date']}, глубина {percent(Fraction(a['max_drawdown_bp']) / BP)}. Вершина достигнута снова {a['recovery_date']} через {a['episode']['rebound_observed']['transitions']} торговых перехода от минимума. В B вершина {usd(b['episode']['peak_nav_micro'])} USD на {b['peak_date']}, первый минимум {usd(b['episode']['trough_nav_micro'])} USD на {b['trough_date']}, глубина {percent(Fraction(b['max_drawdown_bp']) / BP, 2)}. Через {b['episode']['rebound_observed']['transitions']} переходов к концу окна восстановление еще не наступило, срок цензурирован справа

| Участок | Отрезок | Цены | Начисления | Комиссия со знаком | Изменение NAV |
|---|---|---:|---:|---:|---:|
{chr(10).join(legs)}

Денежные столбцы даны в USD и в доле одной фиксированной вершины своего ряда. При отыгрыше B наблюдаемая прибавка составляет {usd(b['episode']['rebound_observed']['signed_micro']['net_micro'])} USD. До вершины на последней дате остается {usd(b['episode']['peak_nav_micro'] - b['terminal_micro'])} USD

Вероятность конечной потери считается по заданной мере режимов. При весах $1/9,4/9,4/9$ и вымышленном конечном NAV третьего режима {usd(supported[0]['terminal_2_micro'])} USD вероятность строгой потери от старта равна {supported[0]['probability_lower']}, а вероятности потерь строго выше {usd(supported[1]['threshold_usd'] * MICRO)} и {usd(supported[2]['threshold_usd'] * MICRO)} USD равны {supported[1]['probability_lower']} и {supported[2]['probability_lower']}. При неизвестном третьем исходе интервал для первой вероятности составляет [{partial[0]['probability_lower']}, {partial[0]['probability_upper']}], а для двух порогов [{partial[1]['probability_lower']}, {partial[1]['probability_upper']}]. Потеря от старта использует конечный NAV, просадка использует собственную предшествующую вершину, вероятность использует веса сценариев. Три режима образуют заданное множество сценариев одного горизонта. Вывод ограничен вымышленными путями и не оценивает рыночный риск или вероятность внутридневного падения
"""


def figure(requests, results):
    width, height = 960, 490
    left, top, right, bottom = 78, 93, 922, 391
    colors = ("#15509a", "#a83b19")

    def x(t):
        return left + (right - left) * t / (len(NAV_DATES) - 1)

    def y(nav):
        return bottom - (bottom - top) * (nav / MICRO - 75_000) / 60_000

    def label(xpos, ypos, value, css, anchor="start"):
        return (
            f'<text x="{xpos:.2f}" y="{ypos:.2f}" class="{css}" '
            f'text-anchor="{anchor}">{escape(value)}</text>'
        )

    a, b = results
    description = (
        f"Два вымышленных ряда с началом {usd(START_NAV)} и итогом {usd(a['terminal_micro'])} USD. "
        f"Ряд A восстановился после просадки {percent(Fraction(a['max_drawdown_bp']) / BP, 2)}. "
        f"Ряд B не восстановился после просадки {percent(Fraction(b['max_drawdown_bp']) / BP, 2)}"
    )
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-labelledby="title description">',
        '<title id="title">Одинаковый итог, разная просадка</title>',
        f'<desc id="description">{escape(description)}</desc>',
        '<style>text{font-family:system-ui,sans-serif;fill:#25324a}.title{font-size:23px;font-weight:650}'
        '.axis{font-size:13px}.note{font-size:14px}.key{font-size:14px;font-weight:600}'
        '.mark{font-size:14px;font-weight:650;paint-order:stroke;stroke:white;stroke-width:5px}</style>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        label(left, 34, "Одинаковый итог, разная просадка", "title"),
        '<path d="M78 61 H113" stroke="#15509a" stroke-width="3"/>',
        label(122, 66, "Ряд A, режим 0", "key"),
        '<path d="M280 61 H315" stroke="#a83b19" stroke-width="3" stroke-dasharray="7 4"/>',
        label(324, 66, "Ряд B, режим 1", "key"),
        label(left - 9, top - 4, "USD", "axis", "end"),
    ]
    for amount in (80_000, 90_000, 100_000, 110_000, 120_000, 130_000):
        pos = y(amount * MICRO)
        stroke = "#9caabd" if amount == 100_000 else "#dce3eb"
        svg.extend([
            f'<path d="M{left} {pos:.2f} H{right}" stroke="{stroke}"/>',
            label(left - 9, pos + 4, usd(amount * MICRO), "axis", "end"),
        ])
    svg.append(f'<path d="M{left} {top} V{bottom} H{right}" fill="none" stroke="#9caabd"/>')
    for t in (0, 42, 84, 126, 168, 210, 252):
        pos = x(t)
        date = NAV_DATES[t]
        svg.extend([
            f'<path d="M{pos:.2f} {bottom} v6" stroke="#9caabd"/>',
            label(pos, bottom + 24, f"{date[8:]}.{date[5:7]}", "axis", "middle"),
        ])
    svg.append(label(right, bottom + 45, "Дата закрытия", "axis", "end"))

    for index, (req, color) in enumerate(zip(requests, colors)):
        nav = [START_NAV, *(row["nav_micro"] for row in req["rows"])]
        points = [f"M{left} {y(nav[0]):.2f}"]
        for t in range(1, len(nav)):
            if nav[t] != nav[t - 1]:
                points.append(f"H{x(t):.2f} V{y(nav[t]):.2f}")
        points.append(f"H{right}")
        dash = ' stroke-dasharray="7 4"' if index else ""
        svg.append(
            f'<path d="{" ".join(points)}" fill="none" stroke="{color}" '
            f'stroke-width="3" stroke-linejoin="round"{dash}/>'
        )

    points = (
        (0, "peak_date", "Вершина A", -42, -13, "start"),
        (0, "trough_date", "Минимум A", 11, 20, "start"),
        (0, "recovery_date", "Восстановление A", 14, 43, "start"),
        (1, "peak_date", "Вершина B", 11, -11, "start"),
        (1, "trough_date", "Минимум B", 11, 25, "start"),
        (1, None, "Общий итог", -10, -29, "end"),
    )
    for index, field, title, dx, dy, anchor in points:
        date = results[index][field] if field else NAV_DATES[-1]
        t = NAV_DATES.index(date)
        amount = requests[index]["rows"][t - 1]["nav_micro"]
        cx, cy = x(t), y(amount)
        color = colors[index] if field else "#25324a"
        svg.append(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="5" fill="white" stroke="{color}" stroke-width="2.5"/>')
        if field == "recovery_date":
            svg.append(
                f'<path d="M{cx + 4:.2f} {cy + 5:.2f} l8 25" stroke="{color}" stroke-width="1.25"/>'
            )
        svg.append(label(cx + dx, cy + dy, f"{title} {usd(amount)}", "mark", anchor))

    svg.append(label(left, height - 19, "252 перехода с вымышленными суммами, восстановление ряда B не наблюдалось", "note"))
    return "\n".join([*svg, "</svg>", ""])
