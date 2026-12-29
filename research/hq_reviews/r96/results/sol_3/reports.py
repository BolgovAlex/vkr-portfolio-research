"""Фрагмент главы, устный ответ и схема условного начисления"""

from xml.sax.saxutils import escape


METHODS = {
    "PREV": "Предыдущая цена",
    "MEAN5": "Среднее пяти цен",
    "MED5": "Медиана пяти цен",
    "PEERS": "Поправка по другим выпускам",
}
LIMITS = (
    "Проверка относится к условным данным разработки США за 2019 и 2021 годы и к отдельным архивным счетам 2020 года",
    "Фактические позиции на спорных датах, официальные закрытия, зачисления и расходуемость денег остаются UNKNOWN",
    "Два совпадающих сообщения CTA служат ценовым ориентиром одного потока",
    "Ошибка на пропусках вне контрольных выборок остается UNKNOWN",
    "Рыночный повтор остается STOP, годовой риск и допуск по S01 остаются UNKNOWN",
)


def fmt(value, digits=None, signed=False):
    if value in ("", None, "UNKNOWN"):
        return "UNKNOWN"
    if digits is None:
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        if signed and value > 0:
            text = "+" + text
    else:
        text = format(value, f"{'+' if signed else ''}.{digits}f")
    return text.replace(".", ",")


def table(header, rows):
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows), ""]


def manuscript(results):
    lines = [
        "### Цена закрытия, право на дивиденд и доступность денег", "",
        "Почему одной восстановленной цены недостаточно для оценки позиции и денег на следующую покупку? "
        "Цена задает стоимость акций после операций. В рассматриваемой модели право определяется количеством до сделки "
        "и номиналом на одну акцию. Деньги из права можно использовать после погашения и перехода к фазе, "
        "в которой они доступны для покупки. Для этих трех величин нужны разные свидетельства", "",
    ]
    if results.get("coverage"):
        a = results["coverage"][-1]
        lines.extend((
            f"В двух отдельных годовых стартах США найдено {a['price_gaps']} пропуска пригодной цены "
            f"({a['signal_gaps']} на сигналах и {a['close_gaps']} на закрытиях). Чтобы определить, какие "
            "пропуски могут влиять на оценку, проверяем объединение двух соседних составов. "
            "Перед сделкой возможен остаток прошлого состава, затем могут появиться бумаги нового. "
            "При неисполненном обязательном выходе следующее решение блокируется", "",
            *table(("Год старта", "Пропуски цены", "Исключены по составу и фазе", "Остались",
                    "Совпали с дивидендным событием"),
                   ((r["period"], r["price_gaps"], r["excluded"], r["remaining"], r["dated_rights_overlap"])
                    for r in results["coverage"][:-1])),
            f"Всего исключены {a['excluded']} записи, остались {a['remaining']} ключей "
            "«год старта, сигнал, дата, выпуск». Все относятся к закрытиям после первого закрытия окна "
            f"и совпадают по дате и выпуску с дивидендом с неподтвержденными условиями. "
            f"Из них {a['kept']} ключей относятся к бумагам в обоих соседних списках, "
            f"{a['new']} к вошедшим и {a['exit']} к выбывшим. По выбывшим бумагам остаток требует цены до подтвержденного "
            "полного выхода. Фактическое владение и причина пропуска остаются неизвестными", "",
            f"Среди {a['event_conditions_missing']} событий с неподтвержденными условиями "
            f"в {a['events_excluded']} случаях входящий остаток исключен. "
            f"Ключи оставшихся {a['dated_rights_overlap']} точно совпадают с ключами ценовой проверки", "",
        ))
    if results.get("right_price_overlap"):
        j = results["right_price_overlap"][0]
        lines.extend((
            f"По {j['cta_matched']} ключам два сообщения консолидированной ленты CTA согласуются с сохраненным ценовым "
            f"ориентиром, по {j['cta_stop']} сопоставление остановлено проверкой даты или схемы (STOP). "
            f"Условный номинал права есть по {j['conditional_rate']} ключам "
            f"({j['rate_carried_outside']} прежних с выплатой за годовой границей и "
            f"{j['rate_added']} дополнительных). Пересечение двух видов свидетельств составляет "
            f"{j['both']} ключей. Еще {j['only_rate']} имеют только условный номинал, "
            f"по {j['neither']} оба поля остаются открытыми", "",
            f"Число совпадений ставок во вторичном ряду сокращается с {j['unscaled_match']} из {j['keys']} "
            f"до {j['scaled_match']} из {j['keys']} после приведения к масштабу цены. "
            f"После приведения расхождение ставок есть по {j['cta_scaled_conflicts']} "
            f"из {j['cta_matched']} ключей с совпавшей ценой CTA. "
            "Согласование цены оставляет отдельный вопрос о валюте и единице суммы "
            "на акцию того времени", "",
        ))
    if results.get("open_events"):
        lines.extend(table(
            ("Выпуск и дата закрытия", "Кандидат цены, USD", "Что известно об условии выплаты"),
            ((r["symbol"] + ", " + r["date"], fmt(r["candidate_close_usd"], 2),
              "Есть число без подтвержденной валюты и суммы на акцию того времени"
              if r["r88_basis"] == "NO_USD_ROW" else
              "В принятой проекции отсутствует подходящая запись о событии с номиналом")
             for r in results["open_events"]),
        ))
        lines.extend((
            "Для каждой из этих дат нужны подтвержденные условия по тому же выпуску, "
            "проверка закрытия и датированная запись о зачислении и расходуемости. "
            "Кандидаты цены и ставки остаются ориентирами", "",
        ))

    masked = results.get("masked_errors", [])
    broad = {v["method"]: v for v in masked if v["sample"] == "MASK_FOUR"}
    narrow = {v["method"]: v for v in masked if v["sample"] == "MASK_EVENT"}
    cta = results.get("cta_errors", [])
    if broad or narrow or cta:
        lines.extend((
            "Точность оценок измеряем на заранее известных закрытиях. Скрываем цену акции p, "
            "получаем оценку b и считаем абсолютную относительную ошибку 10 000 × |b/p − 1| в б.п. "
            "Одна оценка переносит предыдущую цену, две используют среднее и медиану пяти "
            "предыдущих цен. Поправка по другим выпускам умножает предыдущую цену на медианное "
            "дневное отношение цен хотя бы восьми других бумаг. Для нее нужны их закрытия за ту же сессию", "",
        ))
    if broad:
        size = f"{broad['PREV']['n']:,}".replace(",", " ")
        lines.extend((
            f"На {size} общих известных закрытиях средняя ошибка предыдущей цены "
            f"равна {fmt(broad['PREV']['before_bp'], 2)} б.п., с поправкой по другим выпускам "
            f"{fmt(broad['PEERS']['before_bp'], 2)} б.п. У среднего пяти цен она составляет "
            f"{fmt(broad['MEAN5']['before_bp'], 2)} б.п., у медианы "
            f"{fmt(broad['MED5']['before_bp'], 2)} б.п.",
            "",
        ))
    if narrow or cta:
        lines.extend((
            "Отдельная проверка касается вычета известного валового права d из оценки b. "
            "При d > 0 такая поправка улучшает абсолютную ошибку только при b − p > d/2. "
            "Действительно, разность квадратов ошибок после и до вычета равна d² − 2d(b − p)", "",
        ))
        rows = [*narrow.values(), *cta]
        lines.extend(table(
            ("Контрольная выборка", "Ключей", "Способ", "До вычета, б.п.", "После вычета, б.п."),
            (("Известные скрытые закрытия самих дивидендных бумаг" if r["sample"] == "MASK_EVENT"
              else "Спорные закрытия с ориентиром CTA",
              r["n"], METHODS[r["method"]], fmt(r["before_bp"], 2), fmt(r["after_bp"], 2)) for r in rows),
        ))
        if cta:
            lines.extend((f"Семь дат с ориентиром CTA относятся к 2019 году и охватывают {cta[0]['issues']} "
                          "выпуска. Перенос предыдущей цены ухудшается, а поправка по другим "
                          "выпускам улучшается", ""))
        lines.extend(("Ошибка на остальных пропусках и доступность этих оценок "
                      "на момент сигнала остаются неизвестными", ""))

    if results.get("nee_arithmetic"):
        n = results["nee_arithmetic"][0]
        lines.extend((
            f"На примере NextEra Energy (NEE) фиксируем {n['shares']} акций до и после закрытия "
            f"{n['event_date']}. Цена снизилась с {fmt(n['previous_close_usd'], 2)} "
            f"до {fmt(n['event_close_usd'], 2)} USD. Изменение стоимости акций равно "
            f"{n['shares']} × ({fmt(n['event_close_usd'], 2)} − {fmt(n['previous_close_usd'], 2)}) "
            f"= {fmt(n['stock_change_usd'], 2, True)} USD. При условном номинале "
            f"{fmt(n['rate_usd'], 2)} USD на акцию право добавляет {fmt(n['right_usd'], 2)} USD, "
            f"и прирост полной оценки составляет {fmt(n['value_change_usd'], 2, True)} USD. "
            f"Порог смены знака равен {fmt(n['break_even_rate_usd'], 2)} USD на акцию. "
            f"Со ставкой второго ряда {fmt(n['secondary_candidate_rate_usd'], 4)} USD "
            f"на акцию результат был бы {fmt(n['secondary_value_change_usd'], 2, True)} USD", "",
            f"К сигналу {n['next_signal']} из этого права доступно {fmt(n['available_at_signal_usd'])} USD. "
            f"Погашение предусмотрено моделью на закрытии {n['paid_close']}, с открытия "
            f"{n['available_open']} модель допускает использование {fmt(n['available_at_model_open_usd'])} USD. "
            "При погашении требование списывается одновременно с признанием выплаты. "
            "Фактическое зачисление и разрешение брокера на расходование остаются неизвестными", "",
            "![Цена, возникновение права и модельная доступность выплаты](timeline.svg)", "",
        ))
    if results.get("right_price_overlap"):
        j = results["right_price_overlap"][0]
        lines.extend((
            f"Во всех {j['next_signal_zero']} расчетных случаях с определенным номиналом и последующим "
            f"решением внутри года на первом таком решении доступно 0 USD из соответствующего права. "
            f"В остальных {j['no_later_signal_in_window']} условно оцененных случаях следующего решения "
            "в пределах соответствующего года уже нет", "",
        ))

    if results.get("archive_example"):
        a = results["archive_example"][0]
        lines.extend((
            "Отдельный архивный опыт показывает эффект выбора денежной оценки на горизонте месяца. "
            "Для H (Келли с историческим прогнозом) и M (календарный Марковиц) делим NAV H на NAV M "
            "в начале и конце месяца. Месячная разность логарифмического прироста равна "
            "10 000 ln[P(конец)/P(начало)] б.п., где P - это отношение двух NAV", "",
            f"На закрытиях {a['start']} и {a['end']} исключение непогашенных прав с обеих сторон "
            f"меняет разность H−M с {fmt(a['full_month_bp'], 3, True)} "
            f"до {fmt(a['no_rights_month_bp'], 3, True)} б.п. "
            f"Вклад переоценки на начальной границе {fmt(a['start_effect_bp'], 3, True)} б.п., "
            f"на конечной {fmt(a['end_effect_bp'], 3, True)} б.п. "
            f"Их сумма дает {fmt(a['month_shift_bp'], 3, True)} б.п. и меняет знак месяца", "",
            "В сумме за год каждая общая внутренняя граница входит как конец одного месяца и начало другого "
            f"с противоположными знаками. Итоговая поправка к годовой сумме составляет всего "
            f"{fmt(a['year_shift_sum_bp'], 6, True)} б.п., а среднее за 12 месяцев меняется "
            f"с {fmt(a['full_year_mean_bp'], 6, True)} до {fmt(a['no_rights_year_mean_bp'], 6, True)} б.п. "
            "Для архивной пары использованы оценки ее собственных счетов", "",
        ))
    lines.extend((
        "Контрольные ошибки и переоценка описывают данные разработки. Фактические остатки на спорных датах, "
        "официальные закрытия, доступность денег по счету и годовой риск остаются UNKNOWN", "",
    ))
    if results.get("section_issues"):
        lines.extend(_issues(results["section_issues"]))
    return "\n".join(lines)


def _issues(issues):
    return ["### Свидетельства с ограничением", "",
            *(f"- {i['status']} - {section} - {i['reason']}" for section, i in issues.items()), ""]


def defense(results):
    lines = ["## Как отделить цену, право и деньги", "", "### Устный ответ", ""]
    if results.get("coverage"):
        a = results["coverage"][-1]
        lines.extend((
            f"Из {a['price_gaps']} пропусков остались {a['remaining']} ключей, потенциально важных для счета. "
            "Цена оценивает акции, право считается по количеству до сделки, "
            "доступные деньги определяются фазой погашения", "",
        ))
    if results.get("nee_arithmetic"):
        n = results["nee_arithmetic"][0]
        lines.extend((
            f"Условные {n['shares']} акций NEE на закрытии {n['event_date']} теряют "
            f"{fmt(-n['stock_change_usd'])} USD по цене и получают право на {fmt(n['right_usd'])} USD. "
            f"Оценка растет на {fmt(n['value_change_usd'])} USD, для покупки из выплаты доступно "
            f"{fmt(n['available_at_signal_usd'])} USD. Плановое погашение на закрытии {n['paid_close']}, "
            f"первое модельное использование с открытия {n['available_open']}", "",
            "![Временная схема по 100 акциям NEE](timeline.svg)", "",
            "[Точные суммы и ключи примера](nee_arithmetic.csv)", "",
            "[Строки по фазам](nee_timeline.csv)", "",
        ))
    lines.extend((
        "### Вопрос комиссии", "",
        "Если выбранный способ дает меньшую ошибку на известных закрытиях, можно ли заполнить им остальные "
        "пропуски и считать дивиденд доступным для покупки?", "",
    ))
    if results.get("cta_errors") and results.get("masked_errors"):
        a = next(r for r in results["masked_errors"] if r["sample"] == "MASK_EVENT" and r["method"] == "PREV")
        c = results["cta_errors"][0]
        lines.extend((
            f"При вычете права из предыдущей цены средняя ошибка на {a['n']} известных закрытиях "
            f"снижается с {fmt(a['before_bp'], 2)} до {fmt(a['after_bp'], 2)} б.п. "
            f"На {c['n']} спорных закрытиях с ориентиром CTA она растет с "
            f"{fmt(c['before_bp'], 2)} до {fmt(c['after_bp'], 2)} б.п. "
            "Для оценки фактического счета отдельно нужны закрытие нужной фазы, подтвержденные "
            "условия права и запись о расходуемости. Эти данные на спорных датах неизвестны", "",
            "[Скрытые известные закрытия](masked_errors.csv)", "",
            "[Отдельное сопоставление с CTA](cta_errors.csv)", "",
        ))
    else:
        lines.extend(("Для фактического счета нужны закрытие нужной фазы, подтвержденное право "
                      "и запись о расходуемости. Доступность денег остается UNKNOWN", ""))
    if results.get("archive_example"):
        a = results["archive_example"][0]
        lines.extend((
            "### Связь со сравнением портфелей", "",
            f"На самостоятельных архивных счетах H и M в августе {a['year']} исключение прав "
            f"меняет месячную разность с {fmt(a['full_month_bp'], 3, True)} "
            f"на {fmt(a['no_rights_month_bp'], 3, True)} б.п. Соседние члены сокращаются за год, "
            f"поэтому поправка к годовой сумме всего {fmt(a['year_shift_sum_bp'], 6, True)} б.п.", "",
            "[Архивные отношения и поправки границ](archive_example.csv)", "",
        ))
    if results.get("coverage"):
        lines.extend(("[Число пропусков по годовым стартам](coverage.csv)", ""))
    if results.get("right_price_overlap"):
        lines.extend(("[Пересечение оценки цены и номинала](right_price_overlap.csv)", ""))
    if results.get("open_events"):
        lines.extend(("[Открытые условия трех событий](open_events.csv)", ""))
    lines.extend(("[Реестр проверяемых утверждений](claims.csv)", ""))
    if results.get("section_issues"):
        lines.extend(_issues(results["section_issues"]))
    return "\n".join(lines)


def timeline_svg(r):
    def plain_text(x, y, label, size, color="#183145", weight=400):
        return (f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
                f'font-weight="{weight}">{escape(label)}</text>')

    cards = (
        ("Предыдущее закрытие", "До " + r["event_date"],
         "Акции " + fmt(r["previous_position_usd"]) + " USD", "Право 0 USD", "К покупке 0 USD"),
        ("Закрытие и сигнал", r["event_date"], "Акции " + fmt(r["event_position_usd"]) + " USD",
         "Право +" + fmt(r["right_usd"]) + " USD", "К покупке " + fmt(r["available_at_signal_usd"]) + " USD"),
        ("План на закрытие", r["paid_close"], "Погашение " + fmt(r["right_usd"]) + " USD",
         "Остаток права 0 USD", "К покупке 0 USD"),
        ("Первое открытие", r["available_open"], "По календарю модели",
         "Остаток права 0 USD", "К покупке " + fmt(r["available_at_model_open_usd"]) + " USD"),
    )
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="315" viewBox="0 0 1000 315" '
        'role="img" aria-labelledby="title description" font-family="Arial, sans-serif">',
        f'<title id="title">Стоимость, право и деньги по {r["shares"]} акциям NEE</title>',
        f'<desc id="description">{r["event_date"]} возникает условное право на {fmt(r["right_usd"])} USD. '
        f'Плановое погашение {r["paid_close"]}, модельная доступность {r["available_open"]}</desc>',
        '<rect width="1000" height="315" fill="#ffffff"/>',
        plain_text(24, 35, f"От оценки к деньгам  |  {r['shares']} акций NEE", 23, weight=700),
        '<path d="M56 117 H946" stroke="#54817f" stroke-width="2"/>',
    ]
    for i, card in enumerate(cards):
        x = 24 + 244 * i
        lines.extend((
            plain_text(x, 67, card[0], 16, weight=700),
            plain_text(x, 91, card[1], 16),
            f'<circle cx="{x + 36}" cy="117" r="6" fill="#14685f"/>',
            f'<rect x="{x}" y="138" width="220" height="100" rx="8" fill="#edf5f4"/>',
            plain_text(x + 13, 165, card[2], 15),
            plain_text(x + 13, 190, card[3], 15),
            plain_text(x + 13, 215, card[4], 15, "#07534d", 700),
        ))
    lines.extend((
        plain_text(24, 265, f"Изменение оценки акций с правом на сигнале "
                   f"{fmt(r['value_change_usd'], signed=True)} USD", 17, weight=700),
        plain_text(24, 293, "Условная выплата в модели. Фактическое зачисление и доступность остаются UNKNOWN", 15),
        "</svg>", "",
    ))
    return "\n".join(lines)
