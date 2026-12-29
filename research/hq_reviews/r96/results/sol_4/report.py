"""Связный фрагмент рукописи и ответы по тем же числам"""

from fractions import Fraction


SIDES = {"BUY": "Покупка", "SELL": "Продажа"}
LABELS = {"WALK_FULL": "WALK, весь объем", "WALK_MATCHED": "WALK, общая часть", "THIN_MATCHED": "THIN, общая часть"}


def shown(value, digits=2, signed=False) -> str:
    if value in ("", None, "UNKNOWN"):
        return "UNKNOWN"
    sign = "+" if signed else ""
    return format(Fraction(value), f"{sign},.{digits}f").replace(",", " ").replace(".", ",")


def get(row: dict, key: str, digits=2, signed=False) -> str:
    return shown(row.get(key), digits, signed)


def examples(tables):
    rows = tables["execution_example"]
    lines = [
        "| Заявка B и часть исполнения | Акций | Отметка, USD | VWAP, USD | Отклонение, центов на акцию | Отклонение, % | Отклонение, б.п. |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    text = []
    for row in rows:
        side, sample = row["side"], row["sample"]
        values = (get(row, "quantity", 0), get(row, "mark_usd_exact"), get(row, "vwap_usd_exact", 6),
                  get(row, "adverse_cents_exact", 6), get(row, "adverse_pct_exact", 6), get(row, "adverse_bp_exact", 6))
        lines.append(f"| {SIDES[side]}, {LABELS[sample]} | {' | '.join(values)} |")
        if sample != "WALK_FULL":
            continue
        if row["status"] != "OK":
            text.append(f"Для заявки {SIDES[side].lower()} вывод имеет статус {row['status']}")
            continue
        parts = [l for l in tables["example_levels"] if (l["side"], l["sample"]) == (side, sample)]
        equation = " + ".join(f"{l['matched_qty']} × {get(l, 'price_usd_exact')}" for l in parts)
        text.append(
            f"{SIDES[side]} выпуска {row['security_id']} в WALK дает VWAP "
            f"({equation}) / {get(row, 'quantity', 0)} = {get(row, 'vwap_usd_exact', 6)} USD за акцию. "
            f"Номинал составляет {get(row, 'gross_usd_exact')} USD. Отклонение цены обходится в "
            f"{get(row, 'price_cost_usd_exact')} USD, из них {get(row, 'spread_usd_exact')} USD приходятся на "
            f"отклонение лучшей цены от середины и {get(row, 'depth_usd_exact')} USD на проход по глубине. "
            f"Комиссия {get(row, 'fee_usd_exact', 6)} USD начислена на номинал отдельно. "
            f"Затраты относительно отметки с комиссией равны {get(row, 'all_in_usd_exact', 6)} USD"
        )
    if all(r["status"] == "OK" for r in rows):
        buy, sell = (next(r for r in rows if r["side"] == side and r["sample"] == "WALK_FULL") for side in SIDES)
        if (Fraction(buy["adverse_cents_exact"]) < Fraction(sell["adverse_cents_exact"])
                and Fraction(buy["adverse_bp_exact"]) > Fraction(sell["adverse_bp_exact"])):
            text.append(
                f"В WALK покупка теряет {get(buy, 'adverse_cents_exact', 3)} цента на акцию, продажа - "
                f"{get(sell, 'adverse_cents_exact', 3)} цента. Относительный порядок обратный. "
                f"На отметке {get(buy, 'mark_usd_exact')} USD отклонение покупки составляет {get(buy, 'adverse_bp_exact', 3)} б.п., "
                f"на отметке {get(sell, 'mark_usd_exact')} USD отклонение продажи - {get(sell, 'adverse_bp_exact', 3)} б.п. "
                "Разный знаменатель делает одинаковые по масштабу центы разными долями цены"
            )
    return "\n\n".join(text) + "\n\n" + "\n".join(lines)


def books(tables):
    rows = tables["walk_thin"]
    lines = [
        "| Книга | Акций WALK | Акций THIN | Сопоставимое количество | Полные затраты WALK, USD | Полные затраты THIN, USD | Изменение на том же количестве, USD | Эффект изменения количества, USD | Полное изменение, USD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    fields = ("walk_total_usd_exact", "thin_total_usd_exact", "matched_all_in_delta_usd_exact",
              "volume_effect_usd_exact", "full_delta_usd_exact")
    for row in rows:
        m = row["model"]
        quantities = [get(row, field, 0) for field in ("walk_filled", "thin_filled", "matched_qty")]
        money = [get(row, field, 6, i >= 2) for i, field in enumerate(fields)]
        lines.append(f"| {m} | {' | '.join(quantities + money)} |")
    b = next(r for r in rows if r["model"] == "B")
    text = ""
    if b["status"] == "OK":
        text = (
            f"\n\nУ B на {get(b, 'matched_qty', 0)} сопоставимых акциях прирост ценовых затрат за счет глубины "
            f"равен {get(b, 'matched_depth_delta_usd_exact')} USD, изменение комиссии - "
            f"{get(b, 'matched_fee_delta_usd_exact', 6)} USD. Снижение количества на {get(b, 'unfilled_vs_walk', 0)} акцию "
            f"снимает {shown(-Fraction(b['volume_effect_usd_exact']), 6)} USD ранее учтенных затрат. "
            "Тот же механизм виден у H и M. Меньшая сумма затрат на исполненную часть совместима с худшей ценой "
            "на одинаковом количестве. Последствия оставшихся позиций требуют отдельной оценки"
        )
    return "\n".join(lines) + text


def archive_text(tables):
    coverage = tables["archive_coverage"][0]
    comparison = tables["archive_comparison"][0]
    base, high = tables["reserve_example"]
    paragraphs = []
    if coverage["status"] == "OK":
        paragraphs.append(
            f"В трех отдельных годовых стартах США 2019-2021 из {get(coverage, 'submitted', 0)} подач "
            f"в расчет оборота входят {get(coverage, 'recorded', 0)} записей модельного исполнения. "
            f"У {get(coverage, 'missing', 0)} подач запись отсутствует и причина неизвестна. "
            "Из этого архива доступен номинал записанных сделок. Восстановление цены или факта исполнения "
            "для остальных подач требует отдельного свидетельства"
        )
    else:
        paragraphs.append(f"Покрытие записей имеет статус {coverage['status']}")
    if comparison["status"] == "OK":
        paragraphs.append(
            f"В 2020 B и M начинают с одинаковым капиталом {get(comparison, 'start_each_usd_exact', 0)} USD. "
            f"Записанный номинал покупок и продаж B выше на {get(comparison, 'b_minus_m_nominal_usd_exact')} USD. "
            f"Дополнительные {get(comparison, 'extra_bp', 0)} б.п. комиссии на этот избыток дают "
            f"{get(comparison, 'gap_reduction_usd_exact', 6)} USD и уменьшают годовой разрыв B минус M с "
            f"{get(comparison, 'gap_at_3_usd_exact', 6)} до {get(comparison, 'gap_at_10_usd_exact', 6)} USD. "
            f"У каждой из двух книг в этом году {get(comparison, 'b_missing', 0)} подач без записи исполнения. "
            "Положительный годовой разрыв относится к тем же записанным количествам"
        )
    else:
        paragraphs.append(f"Сравнение конечной стоимости на двух ставках имеет статус {comparison['status']}")
    paragraphs.append(
        r"На сигнале используем расчетную кассу $C$, накопленный абсолютный номинал покупок и продаж "
        r"предыдущих записанных партий $Q$ и сумму номиналов всех текущих поданных покупок по лимиту $L$. "
        r"При прежней ставке $f_0$ и новой $f$ остаток после резерва равен "
        r"$C-(f-f_0)Q-(1+f)L$. Первый вычет относится к прежним исполнениям, второй связывает деньги "
        r"до исполнения текущих покупок. Повышение ставки на один базисный пункт уменьшает остаток на $(Q+L)/10\,000$ USD"
    )
    if high["status"] == "OK":
        paragraphs.append(
            f"У B на сигнале {high['signal']} для пакета {high['execution']} расчетная касса "
            f"равна {get(high, 'signal_cash_usd_exact', 6)} USD. По предыдущим партиям записано "
            f"{get(high, 'prior_recorded_nominal_usd_exact')} USD номинала. Повышение с 3 до 10 б.п. "
            f"уменьшает расчетную кассу на {get(high, 'signal_extra_fee_usd_exact', 6)} USD до "
            f"{get(high, 'adjusted_cash_usd_exact', 6)} USD. Лимитный номинал "
            f"{get(high, 'purchase_limits_usd_exact')} USD требует при 10 б.п. резерва "
            f"{get(high, 'reserve_usd_exact', 6)} USD. Здесь возникает первый расчетный дефицит "
            f"{get(high, 'deficit_usd_exact', 6)} USD при 10 б.п."
        )
    else:
        paragraphs.append(f"Первый расчетный дефицит при 10 б.п. имеет статус {high['status']}")
    if base["status"] == high["status"] == "OK":
        paragraphs.append(
            f"На той же дате при 3 б.п. запас составляет {get(base, 'margin_usd_exact', 6)} USD. "
            f"В расчете резерва каждый добавленный базисный пункт стоит "
            f"{get(high, 'margin_reduction_per_bp_usd_exact', 6)} USD. За семь пунктов остаток сокращается на "
            f"{get(high, 'margin_reduction_from_3_usd_exact', 6)} USD, включая "
            f"{get(high, 'reserve_extra_over_3_usd_exact', 6)} USD дополнительного резерва для новой покупки"
        )
    paragraphs.append(
        "Снимок дает условный тест покрытия резерва. Расходуемость кассы сигнала и фактический стакан остаются UNKNOWN. "
        "Смена комиссии в формулах удерживает заявки и исполненные количества фиксированными. Реакция решений, доступность "
        "денег и последующая траектория при новой ставке требуют отдельного торгового опыта"
    )
    return "\n\n".join(paragraphs)


def manuscript(tables) -> str:
    return rf"""## Риск исполнения и глубина стакана

Сколько стоит исполнить одинаковое количество акций при разной глубине стакана? Рассмотрим искусственные снимки на сигнале 28.02.2020. В WALK и THIN цены уровней совпадают, а в THIN доступный объем первых трех уровней меньше. На уровне заявки $q_j$ обозначает записанное исполненное количество по цене $p_j$, $Q=\sum_j q_j$. Средняя цена исполнения равна $\bar P=\sum_j q_jp_j/Q$. Относительное неблагоприятное отклонение от отметки сигнала $P_0$ равно $s(\bar P-P_0)/P_0$, где $s=+1$ для покупки и $s=-1$ для продажи. Умножение на 100 дает проценты, на 10 000 - базисные пункты. VWAP и относительное отклонение определены при положительном исполненном количестве

В USD ценовое отклонение $sQ(\bar P-P_0)$ раскладывается на движение от отметки до середины стакана, отклонение лучшей встречной цены от середины и проход от лучшей цены к средней цене исполнения. Середина в этом примере совпадает с отметкой, поэтому вклад движения равен нулю. Комиссия 3 б.п. (0,03%) начисляется на сумму $Q\bar P$ по ценам исполнения и добавляется к денежной оценке отклонения отдельной строкой

{examples(tables)}

### Один и тот же объем и затраты всего пакета

Сопоставимое количество для каждой заявки равно меньшему из двух исполненных количеств. В обоих режимах берем первые акции в пределах этого количества по записанным уровням. При общей отметке и той же лучшей цене разность ценовых затрат на сопоставимом количестве определяется проходом по глубине. Изменение комиссии от полученных цен считаем отдельно. Полное изменение равно этой сумме плюс разность затрат на оставшиеся за пределами префикса акции. H обозначает Келли с историческим прогнозом, B - Келли с бустингом, M - календарный Марковиц

{books(tables)}

### Комиссия и резерв покупок на архивном счете

{archive_text(tables)}
"""


def defense(tables) -> str:
    b = next(r for r in tables["walk_thin"] if r["model"] == "B")
    buy = next(r for r in tables["execution_example"] if r["side"] == "BUY" and r["sample"] == "WALK_FULL")
    sell = next(r for r in tables["execution_example"] if r["side"] == "SELL" and r["sample"] == "WALK_FULL")
    high = tables["reserve_example"][1]
    annual = tables["archive_comparison"][0]
    if b["status"] == "OK" and buy["status"] == sell["status"] == "OK":
        opening = (
            f"В искусственном стакане около пяти центов на акцию у двух бумаг дают {get(buy, 'adverse_bp_exact', 2)} и "
            f"{get(sell, 'adverse_bp_exact', 2)} б.п., поскольку исходные цены различаются. Для B уменьшение глубины при "
            f"тех же {get(b, 'matched_qty', 0)} акциях добавило {get(b, 'matched_all_in_delta_usd_exact')} USD с комиссией"
        )
        answer = (
            f"При малой глубине исполнилось на {get(b, 'unfilled_vs_walk', 0)} акцию меньше, поэтому "
            f"полные затраты уменьшились на {shown(-Fraction(b['full_delta_usd_exact']))} USD. "
            "Сопоставимые части подорожали, а по оставшимся акциям исчезли затраты записанного исполнения. "
            "Влияние оставшихся позиций на капитал оценивается отдельно"
        )
    else:
        opening = "Проскальзывание выражается долей отметки сигнала, комиссия зависит от номинала исполнения"
        answer = "Сравнение на совпадающем количестве отделяет цену исполнения от изменения объема. Для части учебных записей численный вывод недоступен"
    if high["status"] == annual["status"] == "OK":
        cash = (
            f"При 10 б.п. разрыв B и M в 2020 остается положительным, {get(annual, 'gap_at_10_usd_exact')} USD, "
            f"а на сигнале {high['signal']} у B уже возникает расчетная нехватка {get(high, 'deficit_usd_exact')} USD. "
            "Разрыв получен на фиксированных записях. Резерв учитывает издержки прошлых исполнений и лимиты всех текущих покупок. "
            "Расходуемость денег и фактическое исполнение остаются UNKNOWN"
        )
    else:
        cash = "Для части архивного примера оснований для численного вывода недостаточно. Расходуемость денег и фактическое исполнение остаются UNKNOWN"
    return f"""## Короткий ответ

{opening}

## Почему весь пакет оказался дешевле в тонком стакане?

{answer}

## Можно ли считать годовой результат при 10 б.п. выполнимым?

{cash}

[Записанные уровни учебных примеров](example_levels.csv)

[VWAP, цена и комиссия](execution_example.csv)

[Сопоставимое количество для H, B и M](walk_thin.csv)

[Покрытие архивных исполнений](archive_coverage.csv)

[Разница конечных оценок](archive_comparison.csv)

[Резерв покупок по двум ставкам](reserve_example.csv)

[Ключи численных утверждений](claims.csv)
"""
