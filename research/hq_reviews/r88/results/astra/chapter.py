"""Фрагмент главы из тех же дробей, что и таблицы расчета"""


def n(value, decimals=2):
    return format(value, f".{decimals}f").replace(".", ",")


def pick(rows, **fields):
    value, = (r for r in rows if all(r[k] == v for k, v in fields.items()))
    return value


def section(report, bounds, nee, priority):
    def metric(method, year="ALL", sample="PAIR", weighting="KEY"):
        return pick(report["scores"], year=year, method=method, sample=sample, weighting=weighting)

    def omission(dim, method="PEERS", year="ALL"):
        return pick(bounds, year=year, omit=dim, method=method, sample="PAIR", weighting="KEY")

    transfer = report["transfer"]

    def benchmark(method, sample="PAIR"):
        return pick(transfer["cta_scores"], method=method, year="2019", sample=sample)

    pe = metric("PEERS")
    date = metric("PEERS", weighting="DATE")
    common = metric("PEERS", sample="COMMON")
    lost = report["known"]["losses_by_cause"]["PEERS"]
    issue, session = omission("SECURITY"), omission("DATE")
    weak_s, weak_d = omission("SECURITY", "MEAN5", "2019"), omission("DATE", "MEAN5", "2019")
    weak_mean = metric("MEAN5", "2019")
    rows = []
    for m in ("PEERS", "PREV", "MEAN5", "MED5"):
        a = metric(m)
        years = [n(metric(m, y)["mean_gain_bp"]) for y in ("2019", "2021")]
        rows.append(f"| {m} | {a['wins']}/{a['n']} ({n(100*a['win_share'], 1)}%) "
                    f"| {n(a['mean_bp'])} → {n(a['adjusted_mean_bp'])} "
                    f"| {n(a['p95_bp'])} → {n(a['adjusted_p95_bp'])} "
                    f"| {years[0]} | {years[1]} |")
    peers_cta, prev_cta = benchmark("PEERS"), benchmark("PREV")
    prev_common = benchmark("PREV", "COMMON")
    etr = pick(priority, date="2019-11-06", symbol="ETR", method="PREV")
    may = pick(nee, date="2019-05-31", method="PREV")
    feb = pick(nee, date="2019-02-27", method="MEAN5")
    price = may["candidate_cents"]
    change = price - may["estimate_cents"]
    err = abs(may["adjusted_cents"] - price)
    small = abs(may["secondary_estimate_cents"] - price)
    aug = pick(nee, date="2019-08-28", method="MED5")
    midpoint = 50 * (may["model_rate_usd"] + may["secondary_usd"])
    weekly = " и ".join(n(metric(m, sample="COMMON")["adjusted_mean_bp"])
                       for m in ("MEAN5", "MED5"))
    return f"""### Когда дивиденд помогает восстановить пропущенную цену закрытия

В день отделения дивиденда у владельца акции может возникнуть право на выплату, а сама акция может подешеветь. Если оценка опирается на вчерашний уровень, стоит ли уменьшить ее на сумму дивиденда? Проверим это на условных событиях США, скрывая по одному известному закрытию. Цель проверки - восстановить само закрытие. Стоимость права к нему не прибавляем

Пусть b - исходная оценка, x > 0 - скрытое закрытие, обе величины в центах. Для ставки r в USD на акцию вычитаем d = 100r один раз, только у целевой бумаги. Требуем b > d ≥ 0. Разность квадратов ошибок равна (b − x)² − (b − d − x)² = d[2(b − x) − d]. Поэтому при r > 0 ошибка строго уменьшается, если и только если **b − x > 50r**. При равенстве оценка переходит на другую сторону от закрытия на то же расстояние. При r = 0 обе оценки совпадают. Если b ≤ x, любая положительная допустимая поправка вредна. Граница зависит от скрытой цены и позволяет объяснить исход только после ее наблюдения

#### Проверка на известных закрытиях

Рассмотрены все {pe['n']} событий с единственным условным дивидендом и закрытием, из них {metric('PEERS','2019')['n']} в 2019 году и {metric('PEERS','2021')['n']} в 2021 году. Каждый год начинается отдельно. PREV берет предыдущую цену, MEAN5 и MED5 - среднее и медиану пяти предшествующих цен. PEERS умножает предыдущую цену на медианный коэффициент изменения других бумаг за эту сессию. Во всех четырех случаях множитель при дивиденде заранее равен единице

Ошибка в б.п. равна 10 000 × |b − x| / x. Выигрыш равен исходной ошибке за вычетом новой. В таблице каждая доступная пара имеет равный вес. Стрелка показывает переход от исходной оценки к оценке с вычетом. Последние два столбца дают средний выигрыш за соответствующий год. Процентиль взят по ближайшему рангу вверх

| Способ | Выигрыши / пары | Средняя ошибка, б.п. | 95-й процентиль, б.п. | 2019, б.п. | 2021, б.п. |
|---|---:|---:|---:|---:|---:|
{chr(10).join(rows)}

Наименьшая средняя ошибка после вычета получена у PEERS. На {common['n']} общих событиях ({metric('PEERS','2019','COMMON')['n']} и {metric('PEERS','2021','COMMON')['n']} по годам) она составила {n(common['adjusted_mean_bp'])} б.п. против {n(metric('PREV', sample='COMMON')['adjusted_mean_bp'])} у PREV. Значения для MEAN5 и MED5 соответственно равны {weekly} б.п. На остальных {pe['n']-common['n']} событиях пяти цен подряд не было. Из {pe['losses']} ухудшений у PEERS в {lost['at_or_below_close']} случаях оценка уже была не выше закрытия, еще в {lost['overshoot_from_above']} вычет превысил удвоенное завышение

Если каждой дате дать один голос и разделить его поровну между событиями дня, вычет для PEERS сохраняет преимущество на всей выборке ({date['dates']} дата). Средний выигрыш равен {n(date['mean_gain_bp'])} вместо {n(pe['mean_gain_bp'])} б.п. При равном весе событий исключение одного из {issue['groups']} выпусков за оба года оставляет выигрыш от {n(issue['min_gain_bp'])} до {n(issue['max_gain_bp'])} б.п., исключение одной даты - от {n(session['min_gain_bp'])} до {n(session['max_gain_bp'])} б.п. У MEAN5 в 2019 году выигрыш {n(weak_mean['mean_gain_bp'])} б.п. меняет знак при раздельном исключении {weak_d['changes']} из {weak_d['groups']} дат или {weak_s['changes']} из {weak_s['groups']} выпусков. Без даты {'.'.join(reversed(weak_d['max_at'].split('-')))} он равен {n(weak_d['max_gain_bp'])} б.п. Это проверка чувствительности, события одной даты и одного выпуска могут быть зависимы

#### Перенос на спорные даты

Из {transfer['keys']} спорных случаев условный номинал известен в {transfer['with_model_rate']}. Рассчитать удалось {transfer['status_counts']['OK']} из {transfer['rows']} поправок. Сопоставление с CTA возможно лишь на {transfer['with_cta']} датах 2019 года. Во всех семи парах цены совпали. Обе записи относятся к одному потоку, независимого подтверждения официального закрытия нет. PEERS выиграл {peers_cta['wins']} раза из {peers_cta['n']}, среднее отклонение от CTA снизилось с {n(peers_cta['mean_bp'])} до {n(peers_cta['adjusted_mean_bp'])} б.п. У PREV при тех же {prev_cta['wins']} выигрышах оно выросло с {n(prev_cta['mean_bp'])} до {n(prev_cta['adjusted_mean_bp'])} б.п. На {prev_common['n']} общих датах выигрыш PREV уже положителен ({n(prev_common['mean_gain_bp'])} б.п.). Из сравнения выпадает ETR 06.11.2019 без пятидневной истории, где поправка увеличила ошибку PREV на {n(-etr['cta_gain_bp'])} б.п.

У NEE номинал на дату восстановлен по отчетности, привязка выпуска условна и основана на символе. На 31.05.2019 предыдущая цена равна {int(may['estimate_cents'])} центам, кандидат и CTA дают {int(price)} цент. Для 100 акций изменение цены {int(change)} USD вместе с условным номиналом {n(may['model_rate_usd'])} USD на акцию дает {n(change+100*may['model_rate_usd'])} USD. Ставка {n(may['secondary_usd'],4)} USD из другого масштаба дала бы {n(change+100*may['secondary_usd'])} USD. При номинале на дату ошибка PREV сокращается с {int(-change)} до {int(err)} центов, но меньшая ставка случайно дала бы еще меньшую ошибку ({n(small)} цента). При сравнении двух вычетов больший из них хуже, когда исходное завышение меньше их полусуммы, здесь {n(midpoint,3)} цента. Это верно и для MED5 на 28.08.2019 с завышением {int(aug['estimate_cents']-aug['candidate_cents'])} цент. Близость к цене не подтверждает единицу выплаты

У той же бумаги 27.02.2019 вычет номинала на дату ухудшает даже исходную MEAN5, если условно принять кандидата {int(feb['candidate_cents'])} цент за ориентир. Завышение {n(feb['estimate_cents']-feb['candidate_cents'],1)} цента меньше половины вычета ({n(50*feb['model_rate_usd'],1)} цента). При ставке выше {n(feb['candidate_boundary_usd'],3)} USD ошибка растет и при полном вычете достигает {n(feb['candidate_cents']-feb['adjusted_cents'],1)} цента. Пары CTA за эту дату нет, в статистику CTA этот пример не входит

#### Применимость

При известном номинале и доступных закрытиях других бумаг PEERS с вычетом дает полезный ретроспективный ориентир. Пропуски могут иметь иные причины, чем искусственные маски. Официальная цена, владение и поступление денег остаются неизвестными. Доступность ставки на сигнале не доказана, а PEERS требует закрытия этой же сессии. Использовать оценки в решении или для исполнения нельзя
"""
