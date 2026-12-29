"""Фрагмент рукописи по тем же рассчитанным строкам"""

from fractions import Fraction


def show(value, digits: int = 6) -> str:
    if value in ("", None):
        return "UNKNOWN"
    return format(Fraction(value), f",.{digits}f").replace(",", " ").replace(".", ",")


def usd(value, digits: int = 6) -> str:
    return show(Fraction(value) / 1_000_000, digits) if value not in ("", None) else "UNKNOWN"


def year_bridge(rows):
    out = [
        "| Год | Книга | Один выход, лог. б.п. | Повторное списание, лог. б.п. | Ошибка, б.п. |",
        "|---|---|---:|---:|---:|",
    ]
    for row in rows:
        values = " | ".join(show(row.get(k)) for k in ("once_log_bp", "repeated_log_bp", "error_bp"))
        out.append(f"| {row['year']} | {row['model']} | {values} |")
    return "\n".join(out)


def december_pairs(rows):
    out = [
        "| Год | Пара | По отметкам, лог. б.п. | После выхода, лог. б.п. | Поправка, б.п. |",
        "|---|---|---:|---:|---:|",
    ]
    for row in rows:
        if row["month"] == 12:
            values = " | ".join(show(row.get(k)) for k in ("mark_log_diff_bp", "exit_log_diff_bp", "change_log_bp"))
            out.append(f"| {row['year']} | {row['pair']} | {values} |")
    return "\n".join(out)


def month_example(rows):
    sample = next(r for r in rows if (r["year"], r["month"], r["model"], r["b"], r["f"]) == ("2020", 12, "B", 10, 3))
    if sample["status"] != "OK":
        return "Итог разобранного годового закрытия имеет статус " + sample["status"]
    return (
        f"На закрытии {sample['date']} у B стоимость акций по отметкам равна {usd(sample['stocks_micro'], 2)} USD. "
        f"Скидка {usd(sample['slip_micro'], 6)} USD уменьшает номинал до {usd(sample['gross_micro'], 6)} USD. "
        f"Комиссия с этой суммы составляет {usd(sample['fee_micro'], 9)} USD, "
        f"модельная стоимость счета после выхода равна {usd(sample['value_micro'], 9)} USD. "
        f"Простое сложение двух ставок завышает расход на {usd(sample['overstatement_micro'], 9)} USD. "
        f"Расчетная касса из снимка равна {usd(sample['cash_micro'], 6)} USD. "
        "Сумма после выплаты требований и условной продажи служит оценкой всего счета. Расходуемая касса остается UNKNOWN"
    )


def section(stats, tables) -> str:
    big = stats["largest_repeated_cost_error"]
    if big is None:
        example = "Годовая ошибка повторения для доступных записей имеет статус UNKNOWN"
    else:
        example = (
            f"Наибольшая по модулю годовая ошибка получается у {big['model']} в {big['year']}. "
            f"Один выход дает {show(big['once_log_bp'])} лог. б.п. от старта, "
            f"повторное списание дает {show(big['repeated_log_bp'])} лог. б.п., разница составляет "
            f"{show(big['error_bp'])} б.п. В пересчете на условную конечную стоимость ошибочная формула "
            f"снижает оценку на {usd(-Fraction(big['implied_value_error_micro']), 2)} USD"
        )
    additive = stats["largest_additive_rate_overstatement"]
    largest_additive = (
        f"На всей сетке ставок наибольшее такое завышение составляет {usd(additive['overstatement_micro'], 6)} USD "
        f"у {additive['model']} на {additive['date']} при скидке {additive['b']} б.п. и комиссии {additive['f']} б.п."
        if additive is not None else "Наибольшее завышение имеет статус UNKNOWN"
    )
    extreme = stats["largest_monthly_pair_change"]
    pair_example = (
        f"Наибольший сдвиг разрыва на месячных датах у {extreme['pair']} на {extreme['date']}, "
        f"{show(extreme['change_log_bp'])} б.п. Его объясняет разная стоимость остатка акций в долях NAV"
        if extreme is not None else "Наибольший сдвиг разрыва имеет статус UNKNOWN"
    )
    return rf"""## Месячная дата однократного выхода

Что меняет однократная условная продажа остатка акций при переходе от одной месячной границы к другой? Рассматриваем самостоятельные архивные счета США 2019, 2020 и 2021 годов, каждый с начальной оценкой 100 000 USD. На текущей дате $V=C+A+R+S$ включает расчетную кассу, продажи к расчету, дивидендные права и стоимость акций. Условная продажа заменяет только стоимость акций. Ее номинал $G=S(1-b/10\,000)$, комиссия $F=G f/10\,000$, итог $W=V-S+G-F$

Скидка равна $S b/10\,000$. Если начислить комиссию на исходный номинал и просто сложить ставки, расход окажется завышен на $Sbf/10^8$. При нулевой скидке или комиссии эта ошибка равна нулю. При $b=f=0$ оценка W совпадает с исходной V. Архивные комиссии уже входят в исходную стоимость счета. [Месячные оценки для всех ставок](close.csv)

{month_example(tables['close'])}

{largest_additive}

### Сдвиг разрыва в зависимости от даты

При $b=10$ и $f=3$ на каждой дате считаем накопленный логарифмический рост от общего для книг старта и вычитаем рост правой книги из роста левой. Разность по отметкам равна $10\,000\ln(V_L/V_R)$, после однократного выхода $10\,000\ln(W_L/W_R)$. Изменение разрыва равно разности поправок $10\,000\ln(W_L/V_L)-10\,000\ln(W_R/V_R)$. Число смен знака по всем месячным парам на этих ставках равно {stats['pair_sign_changes_at_focus']}. {pair_example}. [Разрывы на всех месячных датах](monthly_pairs.csv)

{december_pairs(tables['monthly_pairs'])}

### Повторное списание и поправка между границами

Обозначим $\delta_t=\ln(W_t/V_t)$ и $\delta_0=0$ при $W_0=V_0$. Корректная месячная запись $\ln(W_t/W_{{t-1}})=\ln(V_t/V_{{t-1}})+\delta_t-\delta_{{t-1}}$. Соседние поправки сокращаются, остаются исходный рост и одна поправка $\delta_{{12}}$. Напротив, ошибочный коэффициент $W_t/V_{{t-1}}$ добавляет полную $\delta_t$ в каждом месяце. В логарифме годовая ошибка этого произведения против однократного выхода равна $10\,000\sum_{{t=1}}^{{11}}\delta_t$. Она отрицательна, если предыдущие месяцы содержат положительный расход хотя бы в одной точке. Месячные даты здесь описывают разные возможные даты одной продажи. [Месячная сверка коэффициентов](bridge_months.csv)

{year_bridge(tables['bridge'])}

{example}. [Сверка по девяти книгам](bridge.csv), [автономное демо](demo.html)

В расчете удерживаются исходные позиции и денежные статьи до каждой выбранной даты. Модель меняет конечную оценку, а фактическое исполнение, даты зачисления и расходуемость денег остаются UNKNOWN. Архивный расчет относится к разработке и сохраняет {stats['missing_execution_records']} подач без записи исполнения
"""
