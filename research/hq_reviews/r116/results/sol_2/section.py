"""Фрагмент главы об оценке остатка и полноте дневного пути."""


def _n(value):
    return f"{value:,}".replace(",", " ")


def _ratio(n, d):
    percent = f"{100 * n / d:.2f}".replace(".", ",")
    return f"{_n(n)}/{_n(d)} ({percent}%)"


def _methods(summary):
    denominator = summary["input_counts"]["paths"]
    complete = summary["coverage"]["COMPLETE"]
    for name in ("old", "main", "cta_first"):
        row = summary["path_methods"][name]
        yield (f"| {name} | {_ratio(row['observed_ready'], denominator)} | {_ratio(row['complete_ready'], complete)} | "
               f"{row['first_price']} | {row['first_unit']} | {row['first_price_and_unit']} | "
               f"{_n(row['ready_runs'])} | {row['recovery_paths']} |")


def render(summary):
    source = summary["input_counts"]
    coverage = summary["coverage"]
    changes = summary["daily_changes"]["main"]
    classes = summary["daily_totals"]
    membership = summary["path_membership"]["observed"]
    conservative = membership["old_to_main"]
    priority = membership["old_to_cta_first"]
    other = membership["main_to_cta_first"]
    closing = summary["complete_without_next_path"]
    examples = summary["examples"]
    bar = examples["price_restored"]
    no_unit = examples["price_without_unit"]
    conflict = examples["price_conflict"]
    return "\n".join((
        "# Дневная оценка прежнего остатка на стыке путей S04",
        "",
        "На одно закрытие выпуска применяется общая отметка в USD за акцию. Поправка с пустой "
        "ценой оставляет оценку UNKNOWN по этому варианту. После нерешенного действия исходный "
        "путь сохраняет неизвестную единицу до конца. Известная цена действующей акции тогда "
        "остается видимой, стоимость прежнего остатка UNKNOWN. Новый путь ведется со своей "
        "границы и своими сведениями о количестве",
        "",
        f"Обработаны все {_n(source['rows'])} дневных строк {_n(source['paths'])} исходных путей "
        f"по {source['issues']} выпускам. Уникальных ключей выпуска и даты {_n(source['keys'])}, "
        f"из них {_n(source['shared'])} представлены на двух путях. Полный интервал заканчивается "
        f"на первой сессии после календарного месяца удержания. Полных интервалов в панели "
        f"{_n(coverage['COMPLETE'])}. Последние {coverage['CENSORED']} путей "
        f"наблюдаются до {summary['last_session']}, следующего закрытия входа в панели нет. "
        "Все их наблюдаемые оценки пригодны во всех трех вариантах",
        "",
        "| Вариант | Все наблюдаемые даты пригодны | Пригодны среди полных интервалов | Первый отказ по цене | По единице | По обоим | Пригодные участки | Путей с возвратом пригодности |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        *_methods(summary),
        "",
        f"В main добавился {conservative['GAINED']} пригодный путь и выпали {conservative['LOST']}. "
        f"В cta_first добавился {priority['GAINED']} и выпали {priority['LOST']}. "
        f"При переходе с main на cta_first вернулись {other['GAINED']} путей. "
        f"У {_n(closing['paths'])} полных путей выпуск отсутствует в новом пути на общей граничной сессии. "
        f"Для {closing['main_last_ready']} из них последняя оценка старого остатка пригодна по main",
        "",
        f"В main цена появилась в {changes['new_price_BAR'] + changes['new_price_BASIS']} исходно пустых строках. "
        f"Доля строк, где восстановилась оценимость, составила "
        f"{_ratio(changes['rows_gained'], changes['new_price_BAR'] + changes['new_price_BASIS'])}. "
        f"У {changes['new_price_unit_unknown']} строк цена появилась при неизвестной единице. "
        f"Всего неизвестная единица остается на {coverage['unit_unknown_paths']} путях в "
        f"{_n(classes['main_unit'] + classes['main_price_and_unit'])} дневных строках. "
        f"У {changes['lost_price']} ранее оценимых строк main цена стала спорной. "
        "Возвраты пригодности внутри пути относятся к временным разрывам цены, "
        "а состояние с неизвестной единицей остается открытым",
        "",
        "| Выпуск S04 | Сигнал и дата | Изменение |",
        "|---|---|---|",
        f"| {bar['issue']} | {bar['signal']}, {bar['old_first_bad']} | Закрыт пропуск BAR, "
        f"который в прежнем потоке оставался до {bar['old_returns']} |",
        f"| {no_unit['issue']} | {no_unit['signal']}, {no_unit['main_first_bad']} | "
        "Отметка доступна, оценка старого остатка UNKNOWN по единице |",
        f"| {conflict['issue']} | {conflict['signal']}, {conflict['main_first_bad']} | "
        f"Первая неопределенность main по причине {conflict['main_price_reason']} |",
        "",
        "Расчет относится к ограниченной панели S04 за 2010-2021 годы. На дату оценки "
        "используются события той же сессии и ранее накопленное состояние собственного пути. "
        "Доступность исторической версии для сделки, фактическое количество по спорным событиям "
        "и NAV остаются UNKNOWN. Пройдено 0 из 25 лет широкого рынка, рыночный допуск STOP",
        "",
        "[Дневные численности](by_date.csv) | [Затронутые пути и участки](affected_paths.csv) | [Сводка](summary.json)",
        "",
    ))
