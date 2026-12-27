"""Фрагмент рукописи по результатам сверки"""

from decimal import Decimal


def fmt(value, places=2, signed=False):
    number = Decimal(value)
    precision = f"{'+' if signed and number > 0 else ''},.{places}f"
    return format(number, precision).replace(",", " ").replace(".", ",")


def table(pairs, versions):
    pair_rows = [
        "| Год | Пара | NAV, USD | Касса, USD | К расчету, USD | Права, USD | Акции, USD | Просадка, п.п. |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in pairs:
        amounts = [fmt(row[f"delta_{field}_usd"], signed=True) for field in ("nav", "cash", "pending", "rights", "stock")]
        pair_rows.append("| " + " | ".join([str(row["year"]), row["pair"], *amounts,
                                           fmt(row["drawdown_gap_pp"], 3, signed=True)]) + " |")
    version_rows = [
        "| Книга | Первое ненулевое расхождение NAV | Максимум по модулю | Разность NAV на 30.12, USD | Изменение NAV архива 31.12, USD |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for row in versions.values():
        first = (f"{row['first_nonzero_date']}, {fmt(row['first_nonzero_delta_usd'], 6, signed=True)} USD"
                 if row["nonzero_marks"] else "0 USD на всех датах")
        version_rows.append(
            f"| {row['model']} | {first} "
            f"| {row['max_date']}, {fmt(row['max_delta_usd'], signed=True)} USD "
            f"| {fmt(row['last_delta_usd'], signed=True)} | {fmt(row['archive_only_change_usd'], signed=True)} |"
        )
    return "\n".join(pair_rows), "\n".join(version_rows)


def section(tables, status):
    title = "# Учет капитала и просадки на трех годовых стартах США\n"
    if status["status"] != "OK":
        details = "\n".join(f"- {item['status']} {item['key']}" for item in status["issues"])
        return f"{title}\nПолное сопоставление имеет статус {status['status']}\n\n{details}\n\n[Диагностика](status.json)\n"

    books = {(row["year"], row["model"]): row for row in tables["accounts"]}
    versions = {row["model"]: row for row in tables["versions"] if row["field"] == "nav"}
    pairs = tables["pairs"]
    pair_table, version_table = table(pairs, versions)
    sample = next(row for row in pairs if row["year"] == 2019 and row["pair"] == "B-M")
    deepest = max(books.values(), key=lambda row: Decimal(row["drawdown_pct"]))
    recovered = deepest["recovery_status"] == "RECOVERED"
    when = (f"Восстановление отмечено {deepest['recovery_date']}. Длительность в сессиях от пика - "
            f"{deepest['peak_to_recovery_sessions']}, от дна - {deepest['trough_to_recovery_sessions']}" if recovered else
            f"На {deepest['observed_to_date']} восстановление неизвестно, от пика наблюдалось "
            f"{deepest['observed_peak_sessions']} переходов")
    open_count = sum(row["open_episodes"] for row in books.values())
    b, m = books[2020, "B"], books[2020, "M"]
    old_gap = versions["B"]["last_archive_usd"] - versions["M"]["last_archive_usd"]
    current_gap = versions["B"]["last_r68_usd"] - versions["M"]["last_r68_usd"]
    old_end_gap = versions["B"]["archive_only_usd"] - versions["M"]["archive_only_usd"]
    return f"""{title}
Архив включает девять книг прежней реализации. H обозначает исторического Келли, B - Келли с бустингом, M - календарного Марковица. В каждом из трех опытов у каждой книги заново выделено 100 000 USD. Окно 2019 года идет с 31.12.2018 по 31.12.2019, окно 2020 года - с 31.12.2019 по 31.12.2020, окно 2021 года - с 31.12.2020 по 31.12.2021

Капитал на закрытии равен $V_t=C_t+U_t+R_t+S_t$, где $C$ - свободные деньги, $U$ - выручка к расчету, $R$ - требования по выплатам, $S$ - оценка акций. Во всех {fmt(sum(row["marks"] for row in books.values()), 0)} оценках невязка равна 0 USD. На {sum(row["signals"] for row in books.values())} сигналах совпали капитал, три денежных остатка и число положительных позиций. У архивного 2020 исходный статус ABSENT из-за отсутствия поля, календарь и учет проверены по строкам [сверка счетов](accounts.csv) [календари](calendar.csv)

Просадка на дате $t$ рассчитана как $1-V_t/\\max_{{s\\le t}}V_s$ с начальной оценкой в составе ряда. Длительность измерена числом переходов между закрытиями от пика до первой оценки на его уровне или выше. При равном пике используется последнее закрытие перед падением. Самая глубокая просадка среди девяти книг была у {deepest["model"]} в {deepest["year"]} году - {fmt(deepest["drawdown_pct"])}% от пика {deepest["peak_date"]} до дна {deepest["trough_date"]}. {when}. У {open_count} эпизодов восстановление в пределах своего года осталось UNKNOWN [эпизоды](drawdowns.csv)

## Различия капитала и просадок

Каждая строка показывает первую книгу минус вторую на собственном годовом старте. Разность конечного капитала в USD равна сумме четырех вкладов. В таблице суммы независимо округлены до центов. Разность просадок рассчитана в процентных пунктах от относительных максимумов каждой книги

{pair_table}

Разрыв B и M по капиталу отрицателен в 2019 и 2021 годах и положителен в 2020 году. Для B и H знак меняется так же, H завершает все три года выше M. У всех девяти сравнений добавочная максимальная просадка укладывается в ориентир +5 п.п. В 2021 году у B просадка глубже, чем у H и M. Во всех трех парах знак разницы просадок меняется между годами [разложение по парам](pairs.csv)

В 2020 году дно B и M пришлось на {b["trough_date"]}. B вернулся к своему пику {b["recovery_date"]} через {b["trough_to_recovery_sessions"]} сессий от дна, M - {m["recovery_date"]} через {m["trough_to_recovery_sessions"]} сессий

В 2019 году свободная касса B превышает кассу M на {fmt(sample["delta_cash_usd"])} USD, а стоимость пакета акций B ниже на {fmt(abs(sample["delta_stock_usd"]))} USD. После учета выручки к расчету и прав конечный капитал B ниже на {fmt(abs(sample["delta_nav_usd"]))} USD. Касса B выше кассы M во всех трех стартах, преимущество по капиталу наблюдается только в 2020 году. Доходность счета равна $(V_T-V_0)/V_0$ при $V_0=100\\,000$ USD. Свободная касса измеряет деньги, доступные к расходованию, и меняется при переходах между компонентами капитала

## Прежняя и текущая реализации на совпадающих датах 2020 года

Для каждой книги сопоставлены 253 оценки с 31.12.2019 по 30.12.2020. Разность рассчитана как архив минус R68. Колонка за 31 декабря показывает изменение внутри архива относительно его же 30 декабря

{version_table}

На 30 декабря разрыв B и M составляет {fmt(old_gap)} USD в архиве и {fmt(current_gap)} USD в R68, разница между версиями {fmt(old_gap-current_gap, 6, signed=True)} USD. На 31 декабря в архиве разрыв составил {fmt(old_end_gap)} USD, изменение за один день {fmt(old_end_gap-old_gap, signed=True)} USD. Для R68 оценка 31 декабря имеет статус UNKNOWN. Расхождения кассы, выручки к расчету, прав и акций приведены на той же сетке дат [сверка пяти величин](versions.csv)

Результат описывает разработочные старты и условный учет прежней программы. Для текущей программы годовые результаты 2019 и 2021 имеют статус UNKNOWN. По сопоставлению версий доступны разницы опубликованных остатков. Причины этих разниц, фактическое исполнение на рынке и независимое подтверждение преимущества остаются за пределами наблюдения
"""
