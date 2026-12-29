"""Материал о задержке модельной выручки для главы"""

from decimal import Decimal, localcontext

from r99_release import F


def _display(value, divisor, digits):
    if value is None:
        return "UNKNOWN"
    q = F(value) / divisor
    with localcontext() as ctx:
        ctx.prec = max(55, len(str(q.numerator)) + len(str(q.denominator)) + digits)
        result = Decimal(q.numerator) / Decimal(q.denominator)
        return format(result, f",.{digits}f").translate(str.maketrans({",": " ", ".": ","}))


def usd(value, digits=6):
    return _display(value, 1_000_000, digits)


def percent(value, digits=9):
    return _display(value, F(1, 100), digits)


def _table(header, rows):
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows), ""]


def chapter(years, stresses, comparisons, issues):
    lines = [
        "## Какая задержка чистой выручки оставляет средства для резерва", "",
        "На закрытии сигнала берем его архивную кассу C, полный лимитный резерв покупок R "
        "и дополнительные расходы прошлых партий B по покупкам и G по продажам. "
        "После подтвержденного погашения прежней выручки запас равен S = C − R − B − G. "
        "Открытые права и выручка текущей партии остаются за пределами средств для ее резерва", "",
        "Пусть P - чистая скорректированная выручка строго предыдущей партии. Она равна ее записанному "
        "номиналу продаж за вычетом комиссии 3 б.п. и дополнительного расхода продажи с поправкой комиссии. "
        "Если доля α еще недоступна на сигнале, запас уменьшается до S − αP. Для P > 0 максимальная "
        "доля задержки равна min(1, S/P). При нулевом запасе требование к резерву выполняется. "
        "Пустая база и нулевой запас различаются. С сигнала берется одна задержка, остальные даты "
        "и записанные количества фиксированы", "",
        "Параметры x и y заданы в USD объема на уровне одного выпуска по исходной цене, "
        "отдельно для покупки и продажи. Ценовой шаг составляет 1 б.п. от исходной цены "
        "с округлением вверх до цента. На каждом уровне есть только целые акции. "
        "Расчет использует заранее подготовленную совместимую область, объединяя совпавшие "
        "координаты Парето, EQUAL и FULL в одну пару", "",
    ]
    if years:
        numbers = [r for r in years if r["worst_all"]]
        lines.extend((
            "### Наиболее уязвимые сигналы", "",
            *_table(("Год", "Уникальных пар", "Книга и сигнал", "(x, y), USD на уровень",
                     "Запас, USD", "Чистая база, USD", "Предел задержки, %"),
                    ((r["year"], r["computed_pairs"], f"{a['model']}, {a['signal']}",
                      f"({a['x']}, {a['y']})", usd(a["slack_micro"]), usd(a["proceeds_micro"]),
                      percent(a["fraction"], 11))
                     for r in numbers for a in [r["worst_all"]])),
            "В таблице показаны минимальные доли на подтвержденных строках данного года. "
            "Даже положительный остаток после резерва может оказаться пренебрежимо малой частью "
            "недавней чистой выручки", "",
        ))
    if stresses:
        lines.extend((
            "### EQUAL и FULL при той же доле задержки", "",
            "EQUAL - минимальная допустимая одинаковая глубина на обеих сторонах. FULL - глубина, "
            "при которой каждое записанное количество целиком укладывается на первом уровне. "
            "Числа ниже относятся к сопоставимым сигналам с положительной наблюдаемой базой", "",
            *_table(("Год", "Задержка", "Сигналов с базой", "Из них неполных", "Дефицит EQUAL", "Дефицит FULL"),
                    ((r["year"], percent(r["alpha"], 0) + "%", r["matched_positive_bases"],
                      r["matched_incomplete_bases"], r["equal_deficits"], r["full_deficits"]) for r in stresses)),
            "Разность запасов FULL минус EQUAL при доле α равна ΔB + ΔGстар + (1 − α)ΔGпред. "
            "Здесь ΔB - экономия по всем прошлым покупкам, ΔGстар - экономия по продажам раньше "
            "предыдущей партии, ΔGпред - экономия по продажам предыдущей партии. "
            "При задержке 100% экономия по предыдущей продаже уходит из доступного остатка целиком. "
            "При частичной задержке в запасе остается доля этой экономии, равная (1 − α)", "",
        ))
        if all(r["equal_deficits"] == r["full_deficits"] and not r["unknown_comparison"] for r in stresses):
            lines.extend((
                "На контрольных задержках 10% и 100% число дефицитов совпадает. "
                "Разложение дает положительные изменения запаса по отдельным сигналам и показывает, "
                "что выбранные контрольные доли укладываются по одну сторону обоих порогов", "",
            ))
    r = next((r for r in comparisons if (r["year"], r["model"], r["month"], r["alpha"], r["status"])
              == ("2019", "M", 4, F(1, 10), "OK")), None)
    if r is not None:
        alpha = F(1, 1000)
        e = r["equal_slack_micro"] - alpha * r["equal_proceeds_micro"]
        f = r["full_slack_micro"] - alpha * r["full_proceeds_micro"]
        last = r["full_proceeds_micro"] - r["equal_proceeds_micro"]
        lines.extend((
            f"Для M на сигнале {r['signal']} в EQUAL запас {usd(r['equal_slack_micro'])} USD "
            f"при базе {usd(r['equal_proceeds_micro'])} USD дает предел {percent(r['equal_fraction'], 7)}%. "
            f"В FULL запас {usd(r['full_slack_micro'])} USD при базе {usd(r['full_proceeds_micro'])} USD "
            f"дает {percent(r['full_fraction'], 7)}%. При задержке 0,1% остаток составляет "
            f"{usd(e)} USD в EQUAL и {usd(f)} USD в FULL", "",
            f"На этом сигнале выигрыш FULL в запасе при задержке 0,1% равен {usd(f-e)} USD. "
            f"Экономия прошлых покупок дает {usd(r['buy_component_micro'])} USD, более ранних продаж "
            f"{usd(r['older_sales_component_micro'])} USD, доступная часть экономии предыдущей продажи "
            f"{usd((1-alpha)*last)} USD", "",
        ))
    maxima = [r for r in years if r["extension_max"] is not None]
    if maxima:
        lines.extend((
            "### На каких долях FULL устраняет дефицит", "",
            "Для каждого сопоставимого сигнала FULL устраняет дефицит на полуинтервале "
            "(доля EQUAL, доля FULL]. Объединение всех границ дает точные диапазоны без шага сетки. "
            "Таблица показывает первый диапазон с максимальным числом таких сигналов за год. "
            "Границы в таблице округлены, точные дроби доступны в расчетном файле. "
            "Для правого края указано, какой экономии достаточно, чтобы устранить дефицит", "",
            *_table(("Год", "Нижняя доля, % (открыто)", "Верхняя доля, % (включена)",
                     "Дефицитов меньше в FULL", "Только покупки", "Только продажи",
                     "Каждая сторона по отдельности", "Обе стороны вместе"),
                    ((r["year"], percent(a["alpha_lo_exclusive"], 7), percent(a["alpha_hi_inclusive"], 7),
                      a["rescued_signals"], a["buy_sufficient_at_right"], a["sale_sufficient_at_right"],
                      a["either_at_right"], a["joint_only_at_right"])
                     for r in maxima for a in [r["extension_max"]])),
        ))
    lines.extend((
        "Оценка относится к наблюдаемой части прежних записей трех отдельных стартов США. "
        "Продажа без записи оставляет сумму неизвестной. Если у той же партии есть положительная "
        "наблюдаемая выручка, рассчитанная доля относится только к ней. "
        "Фактическая глубина, время погашения и расходуемость денег остаются UNKNOWN", "",
        "[Доля допустимой отсрочки по сигналам и координатам](release.csv)", "",
    ))
    if stresses:
        lines.extend(("[Три слагаемых разницы денежных запасов](comparison.csv)", "",
                      "[Контрольные стрессы EQUAL и FULL](stress_summary.csv)", "",
                      "[Точные интервалы эффекта FULL](delay_intervals.csv)", ""))
    if issues:
        lines.extend(("### Открытые проверки", "",
                      *(f"- {i['status']} - {i['key']} - {i['reason']}" for i in issues), ""))
    return "\n".join(lines)
