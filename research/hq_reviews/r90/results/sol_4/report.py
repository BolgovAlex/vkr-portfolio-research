"""Материал для главы о ценовой части сохраненных счетов"""

from fractions import Fraction


def usd(value, places=2):
    return format(Fraction(value), f".{places}f").replace(".", ",")


def section(summary, tables):
    rows = tables["prices"]
    example = next(row for row in rows if row["path_unknown_held"] == 0
                   and row["entry_gap_status"] == row["exit_gap_status"] == "MATCH")
    partial = tables["held_unknown"][0]
    partial_book = next(row for row in rows if all(
        row[key] == partial[key] for key in ("year", "period", "model")
    ))
    terminal = next(row for row in tables["outside"] if row["post_mark_unpriced_positions"])
    new_fill = next(row for row in tables["executions"] if row["phase"] == "EXIT"
                    and not row["in_old_panel"] and row["in_new_panel"] and row["status"] == "MATCH"
                    and row["side"] == "BUY")
    years = "\n".join(
        f"| {year} | {group['account_intervals']} | {group['entry_exact']} | {group['exit_exact']} |"
        for year, group in summary["year_counts"].items()
    )
    accepted = summary["unique_accepted_status_counts"]
    neighbor = summary["neighbor_statuses"]
    matched = summary["account_counts"]["exit_price_check"].get("MATCH", 0)
    unknown_path = summary["unknown_path_account_intervals"]
    terminal_gap = terminal["mark_minus_nominal_of_unpriced_block_usd"]
    return f"""# Что совпадает в ценах двух соседних партий

Сопоставляем три архивных счета H, B и M на {summary['periods']} месячных интервалах между закрытиями после операций. Годы разработки США 2019, 2020 и 2021 рассматриваются отдельно. Количества после входной партии заданы регистром R90. Между партиями архив R70 дает те же число позиций и число переходов, что и R90, промежуточных партий нет. На {summary['account_counts']['exit_quantity_check'].get('MATCH_NEXT', 0)} внутренних строках счетов подписанные исполнения восстанавливают количества следующего периода. Для последних границ сверяется число позиций после партии [Сверка счетов](prices.csv)

## Как сравниваются оценки

Для старых количеств $q_i$ считаем $V_E=\\sum q_i E_i$ на входе и $V_X=\\sum q_i X_i$ перед выходной партией. Цена одной акции в USD равна цене R80 в центах, деленной на 100. Пусть $M_0$ и $M_1$ - архивные оценки бумаг после входной и выходной партий, $B$ и $S$ - абсолютные номиналы архивных исполненных покупок и продаж на выходе. Сравниваем входной остаток $M_0-V_E$ и условный выходной остаток $M_1-B+S-V_X$. Комиссия сверяется отдельно, оценка бумаг относится к позициям. Для обратного переноса берутся записи FILLED с PRESENT. Остальные заявки сохраняют свой статус

При подписанном объеме сделки $v_i$ и архивной цене $p_i$ ее вклад в выходное расхождение равен $v_i(X_i-p_i)$. Если все отметки известны, выходной остаток равен этому вкладу по всем сделкам плюс разность $M_1$ и стоимости нового состава в этих же отметках. При пропуске отметки можно установить только наблюдаемую часть вклада и общий остаток. Б.п. цены рассчитаны как $10000(p_i/X_i-1)$ от отметки той же сессии, б.п. вклада и отклонения стоимости делятся на $N$, NAV счета после входной партии [Метод](../../../PLAN.md)

## Сверка стоимости

| Год | Строки счетов | Точное совпадение входа | Точное условное совпадение выхода |
| --- | ---: | ---: | ---: |
{years}

Входной и условный выходной остатки составили 0 USD и 0 б.п. от N по всем {summary['account_intervals']} строкам. На входе положительных остатков вне состава {summary['positive_outside_start']}. При этом у {summary['unknown_held_rows']} позиций на {unknown_path} строках счетов исход R80 остается UNKNOWN. Для всех этих позиций доступны цены обоих концов, поэтому ценовое изменение определено отдельно от полной доходности с правами [Позиции с прерванным путем](held_unknown.csv)

На счете {example['model']} с {example['start']} по {example['end']} входная партия включала {usd(example['entry_buy_nominal_usd'])} USD покупок и {usd(example['entry_sell_nominal_usd'])} USD продаж. Позиция после нее стоила {usd(example['start_value_usd'])} USD, перед выходом - {usd(example['end_value_usd'])} USD. После выходной партии архив отметил {usd(example['archive_exit_after_usd'])} USD. Вычет {usd(example['exit_buy_nominal_usd'])} USD покупок и прибавление {usd(example['exit_sell_nominal_usd'])} USD продаж восстанавливают {usd(example['archive_exit_before_via_nominal_usd'])} USD. Изменение стоимости старого состава равно {usd(example['price_change_usd'])} USD или {usd(example['price_change_bp_from_n'], 6)} б.п. от входного NAV {usd(example['n_usd'], 6)} USD

Первый неполный пример - счет {partial['model']}, {partial['security_id']}, {partial['start']} - {partial['end']}. На {partial['quantity']} акциях изменение от {usd(partial['entry_usd'])} до {usd(partial['exit_usd'])} USD за акцию дает {usd(partial['price_change_usd'])} USD. Путь R80 получил UNKNOWN с датой проблемы {partial['first_problem']}. На уровне счета условная оценка перед выходом {usd(partial_book['archive_exit_before_via_nominal_usd'])} USD совпадает с оценкой по X. Вывод ограничен движением цен

## Какие сделки подтверждают совпадение

На соседних границах получено {neighbor.get('X_AND_E', 0)} точных совпадений X и E. Еще {neighbor.get('X_ONLY', 0)} доступны со стороны X и {neighbor.get('E_ONLY', 0)} со стороны E. Для сравнения сделки достаточно одной отметки того же выпуска и той же сессии. Например, на выходе {new_fill['execution']} в счете {new_fill['model']} есть покупка {new_fill['security_id']} с количеством {new_fill['filled_signed']}. Выпуск вошел в новый состав. Совпадение цены {usd(new_fill['model_price_usd'])} USD установлено по E следующего интервала на том же закрытии [Границы](neighbors.csv), [Исполнения по фазам](executions.csv)

Из {summary['unique_accepted_fills']} уникальных архивных исполнений {accepted.get('MATCH', 0)} совпали с отдельной отметкой. По {summary['unique_missing_mark_fills']} исполнениям отметка отсутствует. Это покупки вне прежнего состава на последних границах, где следующий интервал отсутствует. Еще {summary['unique_absent_fills']} отдельных архивных заявок имеют ABSENT, для {summary['absent_reference_statuses'].get('NO_PRICE_REFERENCE', 0)} отсутствует ссылка на цену, для {summary['absent_reference_statuses'].get('OTHER_BOOK_CONTEXT_ONLY', 0)} есть только контекст другой книги. Их фактическое исполнение неизвестно. В {matched} из {summary['account_intervals']} выходных партий полный вклад подтвержденных архивных исполнений определен и равен 0 USD. На остальных {summary['account_intervals'] - matched} известная часть также равна нулю, полный вклад остается UNKNOWN

Например, у {terminal['model']} на {terminal['end']} после вычета стоимости всех размеченных позиций остается {usd(terminal['archive_mark_of_unpriced_block_usd'])} USD стоимости {terminal['post_mark_unpriced_positions']} неразмеченных позиций. Их номинал покупок также {usd(terminal['buy_nominal_of_unpriced_block_usd'])} USD, остаток суммы равен {usd(terminal_gap)} USD. Равенство ограничивает взвешенную сумму цен. Прибавка к стоимости одной позиции и равное уменьшение другой сохраняют такую сумму [Остатки за пределами состава](outside.csv)

## Область применения

Результат сверяет оценки и условные исполненные строки старого архива на трех годах разработки. Точное совпадение цены установлено только там, где есть отдельная отметка выпуска. Фактическое рыночное исполнение, цены по неразмеченным исполнениям и проскальзывание в стакане остаются UNKNOWN
"""
