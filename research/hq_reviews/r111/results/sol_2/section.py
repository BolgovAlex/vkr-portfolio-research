"""Раздел главы по истории составов и устойчивости номера столбца."""


def count(value):
    return f"{value:,}".replace(",", " ")


def rate(numerator, denominator):
    return f"{100 * numerator / denominator:.2f}".replace(".", ",")


def length(value):
    return f"{value:g}".replace(".", ",")


def _pool_rows(tables):
    by_t = {row["t"]: row for row in tables["pools"]}
    for t in (398, 424, 425, 599):
        row = by_t[t]
        overlap = row["overlap"] if row["overlap"] is not None else "н/д"
        yield (f"| {t} | {row['status']} | {row['price7']} | {row['price2']} | {row['market']} | "
               f"{row['full']} | {overlap} |")


def _group_rows(transition):
    for group in ("FIRST", "LAST"):
        row = transition[group]
        yield (f"| {group} | {row['transitions']} | {count(row['kept'])} | {row['shifted']} | "
               f"{row['departed']} | {row['still_in_pool']} | {row['fail_pool']} |")


def _tenure_rows(transition):
    for group in ("FIRST", "LAST"):
        row = transition[group]
        hold = row["tenure"]
        run = row["longest_same_set"]
        yield (f"| {group} | {hold['unique_keys']} | {hold['spells']} | "
               f"{length(hold['median_observed_months'])} | {length(hold['completed']['median_months'])} | "
               f"{hold['right_censored']['count']} | {run['months']}, t={run['start_t']}..{run['end_t']} |")


def render(tables, summary, views):
    checks = summary["checks"]
    statuses = summary["statuses"]
    ready = summary["ready"]
    coverage = summary["identified_pools"]
    both = summary["price2_check"]
    first_cut = views["pick_425_first"]
    full = summary["full_pool_losses"]
    transition = summary["transitions"]
    first, last = transition["FIRST"], transition["LAST"]
    unique = transition["unique_departures"]
    sample = last["max_shift"]
    stay = last["departure_example"]
    long_first, long_last = first["tenure"]["longest"], last["tenure"]["longest"]
    loss_first = rate(first["different_key_at_slot"], first["slot_pairs"])
    loss_last = rate(last["different_key_at_slot"], last["slot_pairs"])
    return "\n".join((
        "# Какая история доступна при формировании составов",
        "",
        "На сигнале t допуск ключа требует price7 на самом сигнале и на 60 ровно заданных прошлых месяцах "
        "от t-61 до t-2. Каждая прошлая метка должна завершиться в день следующего месячного сигнала и быть "
        "доступна строго до отсечки t. Равенство времени публикации и отсечки исключает метку. Пропущенный "
        "выпуск или несозревшая метка исключает конкретный ключ. При пропуске целого нужного месяца "
        "мощность пула неизвестна. На t-1 используется календарная дата конца последней допустимой "
        "метки. Признаки t-1 исключены из проверки. Уже отобранные ключи "
        "упорядочиваются по рангу на текущем сигнале. FIRST и LAST берут по 16 ключей с соответствующего "
        "края списка, в обоих случаях по возрастанию ранга",
        "",
        "### Граница расчетного горизонта",
        "",
        f"Из {checks['calendar']} плановых дат у {statuses['NO_PANEL']} нет месячной панели, у "
        f"{statuses['WARMUP']} не хватает календарной истории. Из {coverage['count']} сигналов, на которых "
        f"размер пула определим, {statuses['THIN']} дают меньше 16 выпусков, а {ready['count']} подряд "
        f"дают оба среза. Первый сигнал {ready['first']['month']}, последний {ready['last']['month']}. "
        f"Это {len(ready['full_management_years'])} полных календарных лет возможных входов управления "
        f"({ready['full_management_years'][0]}-{ready['full_management_years'][-1]}). Сверены все "
        f"{count(checks['members'])} строк состава с номером столбца и все {checks['calendar']} строк "
        f"календаря. В расчетах с отсеченной историей совпали {checks['prefix']} дат",
        "",
        "| Сигнал t | Статус | price7 | price2 | market | full | Пересечение FIRST и LAST |",
        "|---:|---|---:|---:|---:|---:|---:|",
        *_pool_rows(tables),
        "",
        f"В выданной панели price2 и price7 совпадают по {count(both['equal_feature_flags'])} исходным "
        f"строкам, поэтому полные наборы совпали на всех {both['same_keys']} датах с определимым пулом. "
        "Это свойство данного архива, оно не измеряет преимущество фильтра во всей совокупности акций. "
        f"На первом сигнале {first_cut['signal']} окно охватывает t={first_cut['history_from']}.."
        f"{first_cut['history_to']}, а пул содержит {first_cut['price7']} ключа. FIRST начинается "
        f"с {first_cut['keys'][0]}. Первый сигнал дает {ready['maximum_overlap']} общих ключей между "
        "срезами, далее пересечения нет",
        "",
        "### Выход за границу среза и смена столбца",
        "",
        "| Срез | Переходов | Сохранений ключа | Со сменой столбца | Выходов из среза | Из них в price7 | Из них вне price7 |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *_group_rows(transition),
        "",
        f"Из {first['departed'] + last['departed']} выходов {first['still_in_pool'] + last['still_in_pool']} "
        f"связаны с границей среза. При учете одного события на пару (дата, ключ) знаменатель равен "
        f"{unique['pairs']}, из них {unique['slice_only']} сохраняют допуск price7 и "
        f"{unique['failed_pool']} теряют его. Во всех {unique['failed_pool']} случаях ключа нет в текущей "
        f"Для сравнения в полном пуле {full['transitions']} смежная пара дат. На этих переходах "
        f"наблюдалось {full['lost']} выхода, тоже по отсутствию ключа на текущем сигнале. Для ушедших из срезов выпусков "
        f"с текущей строкой выходов из пула по нехватке истории или доступной датировки метки "
        f"{transition['historic_failures']['occurrences']}. По отсутствующему ключу причина пропуска "
        "в исходном рынке неизвестна",
        "",
        f"Например, при t={stay['t']} ключ {stay['key']} покидает LAST, оставаясь в price7 на позиции "
        f"{stay['pool_slot']} (индексация с нуля) и в FIRST на позиции {stay['other_group_slot']}. "
        "Для сохраненного ключа изменение номера столбца равно числу новых ключей перед ним минус "
        "число ушедших перед ним плюс изменение числа сохраненных ключей перед ним. Взаимный порядок "
        f"сохраненных ключей в архиве не менялся. На том же переходе {sample['key']} в LAST "
        f"переходит из столбца {sample['from_slot']} в {sample['to_slot']}. Перед ним добавились "
        f"{sample['entered_before']} ключа и ушли {sample['removed_before']}, поэтому "
        f"номер изменился на {sample['delta']}. В его прежнем столбце оказывается {sample['right_at_old_slot']}",
        "",
        f"Если связывать соседние срезы по номеру столбца, ошибочными будут "
        f"{first['different_key_at_slot']} из {count(first['slot_pairs'])} пар FIRST ({loss_first}%) "
        f"и {last['different_key_at_slot']} из {count(last['slot_pairs'])} пар LAST ({loss_last}%). "
        "В расчетах с обновлением матрицы нужно сопоставлять постоянные ключи и после этого "
        "перестраивать соответствие столбцам на каждой дате",
        "",
        "### Длительность наблюдаемого состава",
        "",
        "| Срез | Уникальных ключей | Непрерывных эпизодов | Медиана видимой длины, месяцев | Медиана завершенных, месяцев | Эпизодов на правой границе | Самый длинный неизменный состав |",
        "|---|---:|---:|---:|---:|---:|---|",
        *_tenure_rows(transition),
        "",
        f"В FIRST самый длинный эпизод у {long_first['key']}. Его длина в месяцах равна {long_first['months']}, "
        f"с t={long_first['start_t']} по t={long_first['end_t']}. В LAST {long_last['key']} присутствует "
        f"все {long_last['months']} месяцев по t={long_last['end_t']}. После последнего сигнала "
        "сведения отсутствуют. Длина этих правых эпизодов измерена только в пределах окна. "
        "Для обеих групп самые длинные неизменные цепочки по множеству ключей совпадают с цепочками "
        "по упорядоченному списку",
        "",
        "Результат характеризует технический отбор в закрепленной версии ограниченного архива США. "
        "Историческое время публикации самих версий признаков отдельно не подтверждено. "
        "Готовые составы не устанавливают доход держателя, ликвидность, права или исполнение. "
        "Пройдено 0 рыночных лет, допуск к торговому расчету STOP, рыночный результат UNKNOWN",
        "",
        "[Размеры пулов](pools.csv) | [Переходы](changes.csv) | [Причины выхода](departures.csv) | "
        "[Сдвиги столбцов](moves.csv) | [Эпизоды](tenure.csv) | [Пример первого сигнала](pick_425_first.json)",
        "",
    ))
