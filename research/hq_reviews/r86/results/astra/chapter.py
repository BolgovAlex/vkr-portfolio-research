"""Воспроизводимый раздел главы об ошибке скрытой цены."""


def number(value, digits=2):
    return f"{float(value):,.{digits}f}".replace(",", " ").replace(".", ",")


def percent(value):
    return number(100*value) + "%"


def section(summary, errors, comparisons, dates, examples, focus, worst):
    def pair(method, year="BOTH", sample="ALL"):
        return next(r for r in comparisons if r["year"] == year and r["sample"] == sample
                    and r["scope"] == "PEERS_" + method)

    def err(method, scope):
        return next(r for r in errors if r["year"] == "BOTH" and r["sample"] == "ALL"
                    and r["method"] == method and r["scope"] == scope)

    previous, weekly = pair("PREV"), pair("MEAN5")
    event = pair("PREV", sample="EVENT")
    ordinary = pair("PREV", sample="NO_EVENT")
    event_session = pair("PREV", sample="EVENT_SESSION")
    other_session = pair("PREV", sample="OTHER_SESSION")
    prev, peers = err("PREV", "OWN"), err("PEERS", "OWN")
    three = {m: err(m, "ALL_THREE") for m in ("PREV", "MEAN5", "PEERS")}
    biggest = next(r for r in dates if r["period"] == "BOTH" and r["sample"] == "ALL"
                   and r["scope"] == "PEERS_PREV" and r["rank"] == 1)
    by_year = []
    for year in ("2019", "2021", "BOTH"):
        for method in ("PREV", "MEAN5"):
            r = pair(method, year)
            by_year.append(f"| {'Оба года' if year == 'BOTH' else year} | {method} | "
                           f"{r['common']} / {r['known']} | {number(r['base_mae_bp'])} | "
                           f"{number(r['peers_mae_bp'])} | {number(r['gain_bp'])} | "
                           f"{number(r['date_gain_bp'])} |")
    sample_rows = []
    for year in ("2019", "2021", "BOTH"):
        for method in ("PREV", "MEAN5"):
            r = pair(method, year, "EVENT")
            sample_rows.append(f"| {'Оба года' if year == 'BOTH' else year} | {method} | "
                               f"{r['common']} / {r['known']} | {number(r['base_mae_bp'])} | "
                               f"{number(r['peers_mae_bp'])} | {number(r['gain_bp'])} | "
                               f"{r['wins']} / {r['ties']} / {r['losses']} |")
    outcomes = []
    for r in (previous, weekly):
        outcomes.append(f"| {r['baseline']} | {percent(r['win_share'])} | {percent(r['tie_share'])} | "
                        f"{percent(r['loss_share'])} | {r['dates_won']} / {r['dates']} | "
                        f"{number(r['top_gain_bp'])} | {percent(r['top_net_share'])} | "
                        f"{number(r['without_top_gain_bp'])} |")
    odd, even = (next(r for r in examples if r["parity"] == parity) for parity in ("ODD", "EVEN"))
    changed = sum(summary["exclusion"][p+"_changed"] for p in ("ODD", "EVEN"))
    eligible = sum(summary["exclusion"][p] for p in ("ODD", "EVEN"))
    coverage = {r["sample"]: r for r in summary["coverage"] if r["year"] == "BOTH"}
    gaps, selected = coverage["GAPS"], coverage["FOCUS"]
    event_gap, other_gap = coverage["GAP_EVENT"], coverage["GAP_NO_EVENT"]
    witness = focus[0]
    by_year_table, event_table, outcome_table = ("\n".join(rows) for rows in (by_year, sample_rows, outcomes))
    return f"""## Можно ли оценить пропущенное закрытие по движению других акций

На данных США за 2019 и 2021 годы движение других бумаг снизило среднюю абсолютную ошибку относительно предыдущей цены с {number(previous['base_mae_bp'])} до {number(previous['peers_mae_bp'])} б.п. для {number(previous['common'],0)} известных закрытий. Практическое ограничение оказалось в истории самой бумаги. Для {gaps['no_prev']} из {gaps['keys']} исходных пропусков отсутствовала опорная цена, хотя у каждой цели было достаточно других бумаг

### Как скрывалась цена

В каждом опыте скрывалось одно условное закрытие. PREV берет непосредственно предшествующую цену той же бумаги в текущем месячном окне. На первой сессии это отметка при сигнале. MEAN5 требует пять последовательных цен. Для PEERS берем только другие активные бумаги состава на исходный сигнал с двумя действительными ценами на смежных сессиях. Закрытие последнего дня окна относится к прежнему составу. Оценка в центах за акцию равна

**PEERSᵢ = PREVᵢ × медиана(CLOSEⱼ / PREVⱼ), j ≠ i**

Требуются не менее восьми доноров. При четном числе берется полусумма двух средних отношений. Для следующего опыта скрытое значение возвращается на место, поэтому ошибки заполнения не накапливаются. Наличие события не определяет выбор доноров. Сравнение использует движение уже завершившейся сессии, время публикации ее цен неизвестно

Для каждой пары методов взяты одни и те же известные закрытия, на которых доступны обе оценки. Ошибка в базисных пунктах равна 10 000 × |оценка / скрытая цена - 1|. Выигрыш равен ошибке ориентира минус ошибка PEERS. Положительное значение означает, что PEERS точнее. В предпоследнем столбце каждый ключ имеет вес 1/N, в последнем сначала усредняются ошибки за дату, затем все доступные даты получают одинаковый вес

| Старт | Ориентир | Общих / известных | Ошибка ориентира | Ошибка PEERS | Выигрыш по ключам | По датам |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{by_year_table}

На едином пересечении трех методов из {number(three['PEERS']['common'],0)} ключей ошибки PEERS, PREV и MEAN5 равны {number(three['PEERS']['mae_bp'])}, {number(three['PREV']['mae_bp'])} и {number(three['MEAN5']['mae_bp'])} б.п. соответственно. Сравнение с недельным средним теряет первые четыре сессии каждого окна и случаи с разрывом истории

### Насколько вывод зависит от нескольких сессий

Для каждой пары даты упорядочены по сумме модулей изменений абсолютной ошибки отдельных бумаг. Рост и снижение ошибки одинаково влияют на отбор. Вклад десяти первых дат в общий выигрыш учитывает знак и делится на полное число общих ключей. Последний столбец рассчитан заново без этих десяти дат

| Ориентир | Победы PEERS | Ничьи | Поражения | Дат с выигрышем | Вклад 10 дат, б.п. | Доля выигрыша | Без 10 дат, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{outcome_table}

Наибольшее суммарное изменение против PREV пришлось на {biggest['date']}. По {biggest['n']} бумагам сигнала {biggest['signal']} средняя ошибка упала с {number(biggest['base_mae_bp'])} до {number(biggest['peers_mae_bp'])} б.п. Вклад даты составил {number(biggest['contribution_bp'],3)} б.п. Вывод для обоих ориентиров сохраняется при равном весе дат и после удаления десяти выделенных сессий

По сравнению с PREV доля абсолютных ошибок свыше 100 б.п. уменьшилась с {percent(prev['above100_share'])} до {percent(peers['above100_share'])}, квантиль 95% с {number(prev['p95_bp'])} до {number(peers['p95_bp'])} б.п. При этом максимальная ошибка PEERS достигла {number(peers['max_bp'])} б.п. на {worst.key[2]} у {worst.key[3]}, против {number(abs(worst.errors['PREV']))} у PREV на том же ключе. Меньшая средняя ошибка не гарантирует защиту от отдельного сильного движения

### Событие у самой бумаги и у других бумаг в тот же день

В таблице ниже событие относится именно к оцениваемой бумаге. Среди известных закрытий таких строк {event['known']}. В последнем столбце указаны победы, ничьи и поражения PEERS по числу ключей

| Старт | Ориентир | Общих / с событием | Ошибка ориентира | Ошибка PEERS | Выигрыш, б.п. | В / Н / П |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{event_table}

В 2019 году для бумаг с событием перенос последней цены оказался точнее PEERS, а в 2021 году точнее оказался PEERS. При объединении двух лет выигрыш PEERS относительно PREV равен {number(event['gain_bp'])} б.п. Если каждой дате дать один голос, он сокращается до {number(event['date_gain_bp'])} б.п. Сравнение охватывает {event['dates']} сессию. PEERS выигрывает в {event['dates_won']} случаях и проигрывает в {event['dates_lost']}, еще в одном средние ошибки совпали. На десять дат с наибольшими изменениями приходится {percent(event['top_net_share'])} суммарного выигрыша

Вне событий самой бумаги выигрыш равен {number(ordinary['gain_bp'])} б.п. на {number(ordinary['common'],0)} общих ключах. Если взять все бумаги дней, когда хотя бы у одной в панели записано событие, выигрыш составляет {number(event_session['gain_bp'])} б.п. на {event_session['dates']} датах против {number(other_session['gain_bp'])} на {other_session['dates']} остальных. Эффект по всем бумагам сессии скрывает различия у самих выпусков с событием

### Почему цель нужно исключить до расчета медианы

Пусть x₁ ≤ … ≤ xₙ - отношения других бумаг. Отношение скрытой бумаги r открывается только для проверки. Обозначим через clip(r, a, b) ближайшую к r точку отрезка [a, b]

- При n = 2m правильная медиана равна (xₘ + xₘ₊₁)/2. Если вернуть цель, центральным элементом станет clip(r, xₘ, xₘ₊₁). Так, {even['date']} у {even['security_id']} при {even['donors']} донорах с целью получилось бы {number(even['with_target_ratio'],9)}, без нее {number(even['without_target_ratio'],9)}
- При n = 2m + 1 правильная медиана b = xₘ₊₁. После добавления цели центральная пара имеет среднее (b + clip(r, xₘ, xₘ₊₂))/2. На {odd['date']} у {odd['security_id']} при {odd['donors']} донорах медиана с целью равнялась бы {number(odd['with_target_ratio'],9)}, без нее {number(odd['without_target_ratio'],9)}

В обоих случаях добавление цели перемещает медиану к скрытому отношению или оставляет на месте. Положительная опорная цена сохраняет это направление. Поэтому включение цели может искусственно уменьшить измеренную ошибку даже при отсутствии полезной связи. На {number(changed,0)} из {number(eligible,0)} известных активных ключей с опорой медиана действительно изменилась. В опубликованных оценках цель всегда исключена

### Что остается неизвестным

Косвенная оценка доступна для {gaps['available']} из {gaps['keys']} дневных пробелов ({percent(gaps['available']/gaps['keys'])}). **Все доступные оценки пропусков пришлись на строки с событием** - {event_gap['available']} из {event_gap['keys']}. Среди {other_gap['keys']} пробелов без события у выпуска подходящей опорной цены не было ни разу. Поэтому для практической задачи особенно важно расхождение результатов на событиях между двумя годами

Для всех {selected['keys']} приоритетных строк нашлись опорная цена и от {selected['min_donors']} до {selected['max_donors']} доноров. Например, {witness['date']} для {witness['security_id']} опорная цена {witness['prev_cents']} центов и медиана {number(witness['median_ratio'],9)} по {witness['donors']} другим бумагам дают {number(witness['estimate_cents'],4)} цента. Статус исходного закрытия по этому ключу остается {witness['recovery']}. Из 20 приоритетных строк в отдельной проверке штаба {sum(r['recovery'] == 'CASH_ONLY' for r in focus)} получили статус CASH_ONLY, остальные остались UNKNOWN. Ни одна из этих строк не включалась в расчет точности

Проверка опирается на условные закрытия из R80, отметки и календарь R82, маски и очередь R86. Ключи пересекаются по датам и истории, ошибки зависимы. У пропусков иная структура причин, включая сомнение в масштабе цены. Перенос точности с известных закрытий на пропущенные не доказан. Метод не подтверждает котировку, цену исполнения, доступность данных внутри дня или результат стратегии. Сигнальные пропуски не заполнялись
"""
