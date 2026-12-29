"""Материал эмпирической главы, рассчитанный из тех же результатов"""

from fractions import Fraction

from account import RATES


def show(value, digits=2):
    if value in ("", None):
        return "UNKNOWN"
    return format(Fraction(value), f".{digits}f").replace(".", ",")


def percent(value, digits=3):
    return show(100 * Fraction(value), digits) if value not in ("", None) else "UNKNOWN"


def main_table(tables):
    pairs = {(r["year"], r["rate_bp"]): r for r in tables["annual_pairs"] if r["pair"] == "B-M"}
    lines = [
        "| Год | 0 б.п. | 3 б.п. | 5 б.п. | 10 б.п. | 25 б.п. | 50 б.п. | Разность просадок при 3 б.п., п.п. | Разность просадок при 10 б.п., п.п. |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for year in ("2019", "2020", "2021"):
        means = " | ".join(show(pairs[year, rate]["mean_bp"], 4) for rate in RATES)
        dd3, dd10 = (percent(pairs[year, rate]["dd_diff_q"]) for rate in (3, 10))
        lines.append(f"| {year} | {means} | {dd3} | {dd10} |")
    return "\n".join(lines)


def cash_table(tables):
    lines = [
        "| Год | Книга | Максимум ставки, б.п. | Определяющий сигнал | Запас на нем при 10 б.п., USD | Первый дефицит при 10 б.п., сигнал и сумма USD |",
        "|---|---|---:|---|---:|---|",
    ]
    cash = {(r["year"], r["model"]): r for r in tables["funding"] if r["rate_bp"] == 10}
    for r in tables["cash_limits"]:
        probe = cash[r["year"], r["model"]]
        cap = show(r["rate_max_bp"], 6) if r["rate_max_q"] else r["bound_kind"]
        signal = r["binding_signals"].replace("|", ", ") or r["bound_kind"]
        deficit = f"{probe['first_known_deficit_signal']}, {show(probe['first_deficit_usd_exact'], 6)}"
        if not probe["first_known_deficit_signal"]:
            deficit = "нет по снимкам" if probe["arithmetic_result"] == "ALL_COVERED" else probe["arithmetic_result"]
        lines.append(f"| {r['year']} | {r['model']} | {cap} | {signal} | "
                     f"{show(probe['margin_at_binding_usd_exact'], 6)} | {deficit} |")
    return "\n".join(lines)


def auxiliary(tables):
    rows = tables["annual_pairs"]
    out = [
        "| Год | B-H при 3 б.п. | B-H при 10 б.п. | H-M при 3 б.п. | H-M при 10 б.п. |",
        "|---|---:|---:|---:|---:|",
    ]
    for year in ("2019", "2020", "2021"):
        scores = {(r["pair"], r["rate_bp"]): r["mean_bp"] for r in rows if r["year"] == year}
        cells = " | ".join(show(scores[pair, rate], 4) for pair in ("B-H", "H-M") for rate in (3, 10))
        out.append(f"| {year} | {cells} |")
    transitions = [r for r in rows if r["practical_changed_from_previous_rate"] == 1]
    sentences = []
    for row in transitions:
        before = RATES[RATES.index(row["rate_bp"]) - 1]
        sentences.append(f"{row['pair']} в {row['year']} между {before} и {row['rate_bp']} б.п.")
    grid_change = ("Категория относительно практических границ меняется только в двух вспомогательных "
                   "сравнениях на сетке" if len(sentences) == 2 and all(r["pair"] != "B-M" for r in transitions)
                   else "Переходы между категориями на сетке")
    changes = f"{grid_change} - {', '.join(sentences)}" if sentences else "На заданной сетке переходов между категориями нет"
    return "\n".join(out) + "\n\n" + changes


def joint_table(tables):
    out = [
        "| Год | Совместный максимум B и M, б.п. | Разрыв B-M при 3 б.п., USD | Разрыв B-M при 10 б.п., USD | Книги с дефицитом при 10 б.п. |",
        "|---|---:|---:|---:|---|",
    ]
    limits = {(r["year"], r["model"]): r["rate_max_q"] for r in tables["cash_limits"]}
    pairs = {(r["year"], r["rate_bp"]): r["annual_end_gap_usd_exact"]
             for r in tables["annual_pairs"] if r["pair"] == "B-M"}
    funding = {(r["year"], r["model"]): r["arithmetic_result"] for r in tables["funding"] if r["rate_bp"] == 10}
    for year in ("2019", "2020", "2021"):
        caps = [limits[year, book] for book in ("B", "M")]
        upper = show(10_000 * min(map(Fraction, caps)), 6) if all(caps) else "UNKNOWN"
        short = ", ".join(book for book in ("B", "M") if funding[year, book] == "DEFICIT")
        uncertain = ", ".join(f"{book} {funding[year, book]}" for book in ("B", "M")
                              if funding[year, book] in {"UNKNOWN", "STOP"})
        disposition = ", ".join(value for value in (short, uncertain) if value) or "нет по снимкам"
        out.append(f"| {year} | {upper} | {show(pairs[year, 3], 6)} | {show(pairs[year, 10], 6)} | {disposition} |")
    return "\n".join(out)


def example(stats, tables):
    witness = stats["positive_BM_with_deficit_at_10bp"]
    if not witness:
        return "Среди установленных результатов при 10 б.п. примера положительной разности B-M с подтвержденным арифметическим дефицитом не выявлено\n"
    packet, annual = witness["packet"], witness["annual"]
    year, rate = packet["year"], packet["rate_bp"]
    amounts = {r["model"]: r for r in tables["annual_books"] if (r["year"], r["rate_bp"]) == (year, rate)}
    reference = next(r for r in tables["annual_pairs"] if (r["year"], r["rate_bp"], r["pair"]) == (year, 3, "B-M"))
    cap = witness["cash_limits"][packet["model"]]
    joint = witness["cash_limits"]
    joint = min(map(Fraction, joint.values())) if all(joint.values()) else None
    joint_bp = show(10_000 * joint, 6) if joint is not None else "UNKNOWN"
    relative = Fraction(annual["annual_relative_q"]) - 1
    margin = Fraction(packet["margin_usd_exact"])
    extra_b = -Fraction(amounts["B"]["end_adjustment_usd_exact"])
    extra_m = -Fraction(amounts["M"]["end_adjustment_usd_exact"])
    fee_prior = show(packet["prior_archived_fee_usd_exact"], 6)
    return f"""### Разница роста сохраняется после нарушения условия кассы

В {year} при {rate} б.п. (0,10%) условный годовой прирост B равен {percent(amounts['B']['return_q'], 6)}%, M - {percent(amounts['M']['return_q'], 6)}%. Конечный разрыв составляет {show(annual['annual_end_gap_usd_exact'], 6)} USD против {show(reference['annual_end_gap_usd_exact'], 6)} USD при 3 б.п. К концу года дополнительные издержки составляют {show(extra_b, 6)} USD у B и {show(extra_m, 6)} USD у M. Разность этих издержек уменьшает преимущество B на {show(extra_b - extra_m, 6)} USD. Отношение годовых коэффициентов роста дает преимущество B на {percent(relative, 6)}%, что соответствует средней месячной разности {show(annual['mean_bp'], 6)} б.п.

Первый арифметический дефицит {packet['model']} при этой ставке возникает на сигнале {packet['signal']} для партии {packet['execution']}. Показанная в архиве касса - {show(packet['signal_cash_usd_exact'], 6)} USD. Возвращаем {fee_prior} USD прежней комиссии по предыдущим партиям и начисляем 0,10% на их номинал {show(packet['prior_gross_usd_exact'], 2)} USD. Поправка равна {show(packet['signal_correction_usd_exact'], 6)} USD, расчетная касса - {show(packet['adjusted_signal_cash_usd_exact'], 6)} USD. Лимитный номинал поданных покупок {show(packet['purchase_limits_usd_exact'], 2)} USD с комиссией требует {show(packet['reserve_usd_exact'], 6)} USD. Дефицит равен {show(-margin, 6)} USD

Верхняя ставка {packet['model']} по всем сигналам этого года равна {cap or 'UNKNOWN'} от номинала, около {show(10_000 * Fraction(cap), 6) if cap else 'UNKNOWN'} б.п. Совместный максимум B и M - около {joint_bp} б.п. Граница включена по точной дроби. Самый жесткий сигнал и первый дефицит при выбранной ставке описывают разные свойства. Первый задает границу для всех ставок, второй показывает, когда уже выбранная ставка впервые нарушает условие. Положительная разность роста при 10 б.п. вместе с дефицитом следует из того, что годовая поправка использует фиксированные исполнения, даже если на предшествующем сигнале этот расчетный резерв не помещается в кассу. [Разложение по партиям и сторонам](packets.csv), [первый дефицит и запас](funding.csv)
"""


def section(stats, tables):
    counts = stats["missing_by_year"]
    total_missing = sum(map(int, counts.values())) if all(counts.values()) else "UNKNOWN"
    by_rate = stats["deficit_books_by_rate_bp"]
    nday = stats["daily_archive_3bp_equal"]
    n_expected = len(tables["daily"])
    positive = sum(n_expected > 0 and n == n_expected for n in stats["count_positive_closes_by_rate_bp"].values())
    positive_text = "для всех шести ставок" if positive == 6 else f"для {positive} из шести ставок"
    bm_3 = next(r for r in stats["comparison_by_rate"] if (r["pair"], r["rate_bp"]) == ("B-M", 3))
    bm_10 = next(r for r in stats["comparison_by_rate"] if (r["pair"], r["rate_bp"]) == ("B-M", 10))
    return rf"""## Рост с дополнительной комиссией и возможность зарезервировать покупки

Для трех самостоятельных стартов США 2019-2021 проверяем, сохраняет ли B преимущество над M при замене прежней комиссии и достаточно ли расчетной кассы для тех же покупок. Каждый старт открывается с 100 000 USD на последнем закрытии предыдущего декабря. Сравнение идет по 12 полным календарным месяцам, на одинаковых датах H, B и M. Закрытие 31.12.2020 входит в расчет. Между стартами капитал не переносится

### Дневная поправка и месячная разность

При ставке $f$ на каждую сторону к сохраненной стоимости на закрытии $V(t)$ прибавляем накопленную прежнюю комиссию $K(t)$ и вычитаем $fQ(t)$, где $Q(t)$ - абсолютный номинал записанных покупок и продаж от начала года до этого закрытия включительно. Накопление на стартовой дате равно нулю. Изменение стоимости одним числом применяется на каждом закрытии, разницу в расходах не инвестируем. Для партии изменение комиссии на покупках равно $(f-0.0003)Q_b$, на продажах $(f-0.0003)Q_s$

Ставка 3 б.п. точно вернула {nday} дневных оценок, включая стартовые. Положительная стоимость на всех закрытиях проверена {positive_text}. Суммы и даты по партиям приведены отдельно. [Дневные значения](daily.csv), [номиналы и комиссии](packets.csv)

Месячная разность - разность логарифмов отношения стоимости на двух границах месяца. Среднее по 12 месяцам равно логарифму отношения годовых коэффициентов роста, деленному на 12. Практические границы проверяем по точным годовым отношениям 1,005 и 1/1,005. Положительной границе соответствует {show(stats['practical_monthly_bp'], 6)} б.п. в среднем за месяц. Просадку считаем от дневного пика с учетом стартового закрытия. В таблице каждая из первых шести оценок - средняя месячная разность B минус M в б.п., два последних столбца - разность максимальных дневных просадок в процентных пунктах

{main_table(tables)}

Среднее трех годовых средних на равных весах для B-M составляет {show(bm_3['equal_year_mean_monthly_bp'], 4)} б.п. при 3 б.п. комиссии и {show(bm_10['equal_year_mean_monthly_bp'], 4)} б.п. при 10 б.п. Диапазон годовых средних при 10 б.п. от {show(bm_10['min_monthly_bp'], 4)} до {show(bm_10['max_monthly_bp'], 4)} б.п. в месяц. Сильный положительный 2020 год сочетается с отрицательной разностью в двух других стартах. [Все месяцы](monthly_pairs.csv), [все пары и ставки](annual_pairs.csv), [максимумы просадки и даты](annual_books.csv)

Вспомогательные пары в тех же единицах показывают, откуда идет различие B-M. H-M положительна уже до замены комиссии. В 2020 дополнительное преимущество B над H увеличивает разрыв с M. В остальных стартах отрицательная разность B-H перевешивает положительную H-M

{auxiliary(tables)}

### Резерв покупок по каждому сигналу

Обозначим расчетную кассу сигнала $C$, номинал всех поданных покупок по лимиту $L$, прежние комиссии и номиналы только завершенных предыдущих партий $K_{{<}}$ и $Q_{{<}}$. Тогда остаток после резерва равен $C+K_{{<}}-L-f(Q_{{<}}+L)$. При положительном знаменателе верхняя ставка равна $(C+K_{{<}}-L)/(Q_{{<}}+L)$, равенство допускается. При нулевом знаменателе условие сводится к знаку $C+K_{{<}}-L$. Граница книги - минимальная из границ ее сигналов. Суммы продаж к расчету и будущие выплаты к кассе не прибавляем

Число книг с дефицитом по хотя бы одному сигналу из девяти - {', '.join(f'{rate} б.п. - {by_rate[rate]}' for rate in RATES)}. Каждую строку после первого дефицита читаем как статическую проверку отдельного архивного снимка. Состояние счета дальше не переносим

{cash_table(tables)}

Ставки в таблице округлены для чтения. Равенство проверяется по точному отношению. [Точные границы](cash_limits.csv), [запас и первые дефициты для шести ставок](funding.csv)

### Граница покрытия и денежный разрыв B-M

{joint_table(tables)}

{example(stats, tables)}
### Область вывода

За три года {total_missing} подач без записи исполнения, по годам {counts['2019']}, {counts['2020']}, {counts['2021']}. Отсутствие такой записи оставляет статус UNKNOWN для фактического исполнения. Расходуемость суммы в снимке кассы также UNKNOWN. Поправка в 10 б.п. отвечает на вопрос об издержках фиксированных записей. Новый торговый опыт потребовал бы заново проверить поданные количества, цены исполнения, доступность денег по датам и последующую траекторию. Все результаты относятся к данным разработки прежней условной версии США
"""
