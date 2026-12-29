"""Фрагмент главы об общей части и собственных номиналах книг"""

from fractions import Fraction


def number(value, places=6):
    return "UNKNOWN" if value is None else format(Fraction(value), f".{places}f").replace(".", ",")


def usd(micro, places=6):
    return number(Fraction(micro, 1_000_000), places) if micro is not None else "UNKNOWN"


def section(data):
    summary = data["summary"]
    rows = data["pairs"]
    parts = {(r["year"], r["pair"], r["part"]): r for r in data["parts"]}
    broad = next(r for r in rows if (r["year"], r["pair"]) == ("2019", "H-B"))
    example = next(r["result"] for r in data["examples"]
                   if r["year"] == "2019" and r["case"] == "SAME_PRICE_DIFFERENT_SIZE")
    isolated = example["totals"]
    sample = example["rows"][0]
    largest = summary["largest_absolute_quote_move_diff_dates"][0]
    key = tuple(largest[name] for name in ("year", "pair", "date"))
    day = next(r for r in data["daily"] if (r["year"], r["pair"], r["date"]) == key)
    daily_example = next(r for r in data["daily"] if (r["year"], r["pair"], r["date"]) == ("2019", "H-B", "2019-11-01"))
    table = []
    for r in rows:
        year, pair = r["year"], r["pair"]
        common = parts[year, pair, "common"]
        table.append(
            f"| {year} {pair} | {usd(common['left_fees_micro'])} | "
            f"{usd(parts[year, pair, 'same_side_quantity']['quote_move_diff_micro'], 2)} | "
            f"{usd(parts[year, pair, 'opposite_side']['quote_move_diff_micro'], 2)} | "
            f"{usd(parts[year, pair, 'different_security']['quote_move_diff_micro'], 2)} | "
            f"{usd(r['quote_move_diff_micro'], 2)} | {number(r['quote_move_diff_bp'])} |"
        )
    extreme = []
    for r in sorted(data["extreme_rows"], key=lambda row: (-abs(row["quote_move_diff_micro"]), row["security_id"], row["side"])):
        if (r["year"], r["pair"], r["date"]) != key:
            continue
        left = r["left_filled_signed"] if r["left_filled_signed"] is not None else "-"
        right = r["right_filled_signed"] if r["right_filled_signed"] is not None else "-"
        mark = r["left_signal_mark_cents"] or r["right_signal_mark_cents"]
        close = r["left_close_cents"] or r["right_close_cents"]
        extreme.append(
            f"| {r['security_id']} {r['side']} | {mark} / {close} | {left} | {right} | {r['common_quantity']} | "
            f"{usd(r['left_quote_move_micro'], 2)} | {usd(r['right_quote_move_micro'], 2)} | "
            f"{usd(r['quote_move_diff_micro'], 2)} |"
        )
    right_left = Fraction(isolated["quote_move_diff_micro"] * 10_000, isolated["signal_nominal_diff_micro"])
    table, extreme = "\n".join(table), "\n".join(extreme)
    return f"""# Что совпадает в исполнениях двух портфелей

Сопоставляем три пары H-M, H-B и B-M отдельно в календарях США 2019 и 2021 годов. Используем {summary['archive_order_rows']} подтвержденных строк учебного архива R92, по 12 датам пакетов на старт. Исследование относится к исполнениям по следующему Close. Отметка сигнала известна до подачи, Close поступает на закрытии следующей сессии. Версия входов {summary['base_sha']} [Дневные суммы](daily.csv)

## Правило сравнения

Ключ совпадения - день исполнения, выпуск и сторона. Для одинаковой стороны берем минимум двух абсолютных исполненных количеств. Остатки учитываем у каждой книги. При покупке в одной книге и продаже в другой общий объем равен нулю. Сравнение двух книг сохраняет обе операции. Разложения номинала, комиссии и ценового отклонения складываются по каждой книге точно в ее исходные суммы [Построчное разложение](orders.csv)

Для исполненного подписанного количества $q$, отметки $M$ и следующего Close $C$ ценовое отклонение равно $q(C-M)$ в центах, положительный знак означает ухудшение. В знаменателе относительной меры стоит собственный абсолютный сигнальный номинал $W$ каждой книги. Относительное сравнение равно $10000(Q_L/W_L-Q_R/W_R)$. Если один номинал равен нулю, разность относительных мер UNKNOWN. Деление разницы USD на разницу номиналов дает наклон между точками $(W_L,Q_L)$ и $(W_R,Q_R)$. Он может быть отличным от нуля даже при равных ставках и теряет смысл при совпадающем номинале. Комиссии учитываются отдельно по исполненному номиналу [Сводка пар](pairs.csv)

## Что сократилось в архиве R92

В таблице комиссия общей части указана на одну книгу, одинаковая сумма сокращается в разности. Разрыв USD относится к изменению цены между сигналом и Close. Общая часть дала 0 USD разницы по всем шести парам. Остальные три компонента приведены со знаком левая книга минус правая [Компоненты](parts.csv)

| Год и пара | Комиссия общего объема, USD | Остаток одной стороны, USD | Противоположные стороны, USD | Выпуски только одной книги, USD | Вся разность, USD | Разность, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

В 2019 году годовая разность ценовых отклонений H-B составляет {usd(broad['quote_move_diff_micro'], 2)} USD, разность ставок {number(broad['quote_move_diff_bp'])} б.п. Знак меняется и в отдельной партии 2019-11-01, где результат H-B равен {usd(daily_example['quote_move_diff_micro'], 2)} USD и {number(daily_example['quote_move_diff_bp'])} б.п. Масштаб книги и среднее отклонение на ее номинале отвечают на разные вопросы. Общий объем H-B дает одинаковое денежное отклонение. После деления на полные номиналы книг его вклад в разность ставок равен {number(parts["2019", "H-B", "common"]["quote_move_contribution_bp_on_book_bases"])} б.п.

## Дата наибольшего денежного разрыва

На {largest['date']} у {largest['pair']} ценовая разность {usd(largest['quote_move_diff_micro'], 2)} USD. У выбранной пары собственные сигнальные номиналы {usd(day['left_signal_nominal_micro'], 2)} и {usd(day['right_signal_nominal_micro'], 2)} USD. Отклонения равны {number(day['left_quote_move_bp'])} и {number(day['right_quote_move_bp'])} б.п., разность {number(day['quote_move_diff_bp'])} б.п. В этой партии знаки обеих мер согласны. Зеркальная пара B-M достигает того же модуля, поскольку в сохраненном R92 H и M совпадают [Экстремумы](maxima.csv), [Строки на дате максимума](extreme_rows.csv)

| Выпуск и сторона | Сигнал / Close, центов | Исполнено слева | Исполнено справа | Общая часть, акций | Слева, USD | Справа, USD | Разность, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{extreme}

## Изолированная проверка на R93

На {example['through']} в одной и той же бумаге {sample['security_id']} тестовые размеры {sample['left_filled_signed']} и {sample['right_filled_signed']} акций имеют отметку {sample['left_signal_mark_cents']} и Close {sample['left_close_cents']} центов. Ценовые эффекты {usd(isolated['left_quote_move_micro'], 2)} и {usd(isolated['right_quote_move_micro'], 2)} USD различаются. Относительный сдвиг в обеих книгах равен {number(isolated['left_quote_move_bp'])} б.п., ее разность 0. Деление разности USD на разность номиналов дало бы {number(right_left)} б.п. Обе величины проверены в независимых состояниях с заданными объемами [Изолированные ответы](examples.json)

Расчет R92 сохраняет старую учебную конфигурацию. Различия целей и исполнений первой даты общей сборки R93 остаются UNKNOWN. Фактическое рыночное исполнение и проскальзывание в стакане также UNKNOWN
"""
