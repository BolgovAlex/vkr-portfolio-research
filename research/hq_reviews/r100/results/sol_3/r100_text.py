"""Раздел главы из проверенных выходных величин"""

from decimal import Decimal, localcontext

from r100_money import F, MAIN_B, MAIN_F


def _display(value, divisor, digits, signed=False):
    if value is None:
        return "UNKNOWN"
    q = F(value) / divisor
    with localcontext() as ctx:
        ctx.prec = max(55, len(str(q.numerator)) + len(str(q.denominator)) + digits)
        number = Decimal(q.numerator) / Decimal(q.denominator)
        return format(number, f"{'+' if signed else ''},.{digits}f").translate(str.maketrans({",": " ", ".": ","}))


def usd(value, digits=2, signed=False):
    return _display(value, 1_000_000, digits, signed)


def percent(value, digits=4):
    return _display(value, F(1, 100), digits)


def _table(header, rows):
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows), ""]


def chapter(ends, orders, claims, common, f, issues):
    lines = [
        "## Расчетная касса, условный выход и неполное получение прав", "",
        "Как меняется сравнение книг, когда к расчетной кассе последовательно добавляют продажи "
        "и дивидендные права? Исходный NAV равен C + A + R + S. Здесь C - расчетная касса, "
        "A - выручка прежних продаж к расчету, R - начисленные права, S - стоимость акций по отметкам", "",
        "В однократной условной продаже чистая выручка равна P = S(1 − b/10 000)(1 − f/10 000). "
        "Комиссия берется с номинала после скидки b. Сравниваем кассу C, стоимость после расчета "
        "всех продаж C + A + P и полную стоимость после выхода W = C + A + P + R. "
        "Доступность этих сумм для новой покупки или вывода требует отдельного подтверждения. "
        "Расчетная касса может включать уже зарезервированные деньги", "",
    ]
    baseline = [r for r in ends if (r["b"], r["f"]) == (MAIN_B, MAIN_F)]
    if baseline:
        lines.extend((
            "### Последнее закрытие каждого года", "",
            "H - Келли с историческим прогнозом, B - Келли с бустингом, M - календарный Марковиц. "
            "Скидка равна 10 б.п., комиссия 3 б.п. Суммы в USD, доля кассы рассчитана от W", "",
            *_table(("Год", "Книга", "Архивный NAV", "Касса C", "Доля C, %", "Старые продажи A",
                     "Чистая выручка выхода P", "Права R", "После выхода W"),
                    ((r["year"], r["model"], usd(r["nav_micro"]), usd(r["cash_micro"]),
                      percent(r["cash_share_of_value"], 2), usd(r["sales_micro"]),
                      usd(r["net_micro"]), usd(r["rights_micro"]), usd(r["value_micro"])) for r in baseline)),
            f"В архиве подтвержден ноль по старым продажам к расчету на {f['end_zero_sales']} из "
            f"{len(baseline)} конечных срезов и на {f['monthly_zero_sales']} из "
            f"{f['monthly_book_rows']} месячных оценок книг. Первая прибавка к кассе в этих срезах "
            "состоит из чистой выручки модельного выхода", "",
        ))
        cash_shares = [r for r in baseline if r["cash_share_of_value"] is not None]
        if cash_shares:
            low = min(cash_shares, key=lambda a: a["cash_share_of_value"])
            high = max(cash_shares, key=lambda a: a["cash_share_of_value"])
            lines.extend((
                f"Доля расчетной кассы в полной оценке выхода составляет от "
                f"{percent(low['cash_share_of_value'], 2)}% у {low['model']} за {low['year']} год до "
                f"{percent(high['cash_share_of_value'], 2)}% у {high['model']} за {high['year']} год", "",
            ))
    if orders:
        moves = f["stage_moves"]
        lines.extend((
            f"На {f['end_pair_rows']} сочетаниях года, пары и ставки смена знака при переходе "
            f"от кассы к оценке после расчета продаж встречается в "
            f"{moves['cash_to_after_sales'].get('FLIP', 0)} случаях. "
            f"При добавлении прав таких случаев {moves['after_sales_to_value'].get('FLIP', 0)}. "
            f"При сравнении архивного NAV и полной стоимости выхода таких случаев "
            f"{moves['nav_to_value'].get('FLIP', 0)}. "
            f"Число равенств на стадиях кассы, расчета продаж и полной стоимости составляет "
            f"{f['end_stage_ties']['cash_sign']}, {f['end_stage_ties']['after_sales_sign']} и "
            f"{f['end_stage_ties']['value_sign']} соответственно", "",
        ))
        annual = f["cash_stage_flip_pairs_by_year"]
        if f["stage_moves"]["cash_to_after_sales"].get("UNKNOWN", 0) == 0:
            pairs_by_year = ", ".join(f"{year} - {', '.join(annual[year]) or 'нет смен знака'}" for year in annual)
            lines.extend((f"Добавление выручки меняет знак в следующих сравнениях по годам. {pairs_by_year}", ""))
        ex = next((r for r in orders if (r["year"], r["pair"], r["b"], r["f"], r["status"])
                   == ("2019", "B-M", MAIN_B, MAIN_F, "OK")), None)
        if ex:
            lines.extend((
                f"В 2019 году при этих ставках касса B превышает кассу M на "
                f"{usd(ex['cash_gap_micro'], 6)} USD. Разность после расчета продаж равна "
                f"{usd(ex['after_sales_gap_micro'], 6, True)} USD, так как разность чистой выручки "
                f"выхода составляет {usd(ex['exit_net_gap_micro'], 6, True)} USD. "
                f"Права добавляют {usd(ex['rights_gap_micro'], 6, True)} USD к оценке B относительно M, "
                f"и полная разность составляет {usd(ex['value_gap_micro'], 6, True)} USD", "",
            ))
    if claims:
        lines.extend((
            "### Как доля получения прав меняет порядок на месячных датах", "",
            "Каждое месячное закрытие представляет отдельную дату условной продажи. "
            "Для сравнения двух книг используем один коэффициент v от 0 до 1. "
            "Разность равна Δ(v) = Δ₀ + vΔR, где Δ₀ - разность C + A + P, а ΔR - разность прав. "
            "Границы разности равны минимуму и максимуму из Δ₀ и Δ₀ + ΔR. "
            "Если ΔR отлично от нуля, равенство достигается при v = −Δ₀/ΔR в пределах [0,1]. "
            "При ΔR = 0 разность постоянна и равенство на всем отрезке требует Δ₀ = 0", "",
            f"На {f['monthly_dates']} датах получены {f['claim_rows']} парных сравнений. "
            f"Знак меняется в {f['strict_claim_flips']} сравнениях. "
            f"Нулевая разность прав есть в {f['zero_rights_gap']} сравнениях, "
            f"из них в {f['two_zero_rights']} права равны нулю в обеих книгах. "
            f"Нулевой базовый разрыв Δ₀ встречается в {f['zero_gap_v0']} случаях. "
            f"В {f['monthly_zero_rights']} месячных оценках отдельных книг подтвержден ноль прав, "
            f"в {f['monthly_zero_stock']} - ноль стоимости акций", "",
        ))
    zero_positive = next((r for r in f["zero_slope_rows"] if r["left_rights_micro"] > 0), None)
    if zero_positive is not None:
        lines.extend((
            f"Например, на {zero_positive['date']} у {zero_positive['pair']} обе суммы прав равны "
            f"{usd(zero_positive['left_rights_micro'])} USD, поэтому разность оценки "
            f"{usd(zero_positive['gap_v0_micro'], 6, True)} USD постоянна при любом v", "",
        ))
    if f["roots"]:
        lines.extend(_table(
            ("Дата", "Пара", "Δ при v = 0, USD", "Δ при v = 1, USD", "Точный v равенства", "v, %"),
            ((r["date"], r["pair"], usd(r["gap_v0_micro"], 6, True), usd(r["gap_v1_micro"], 6, True),
              r["v"], percent(r["v"], 7)) for r in f["roots"]),
        ))
    bounds = f["largest_full_assumption_error"]
    if bounds is not None:
        lines.extend((
            "Цена предположения о полном получении прав для пары равна (1 − v)ΔR со знаком. "
            f"На проверенных датах наибольшая абсолютная поправка составляет "
            f"{usd(bounds['max_full_assumption_error_micro'])} USD для {bounds['pair']} "
            f"на {bounds['date']}. Полное признание прав сдвигает разность этой пары с "
            f"{usd(bounds['gap_v0_micro'], 6, True)} до {usd(bounds['gap_v1_micro'], 6, True)} USD", "",
        ))
    widest = f["largest_absolute_gap"]
    if widest is not None:
        low, high = (widest[k] for k in ("low_micro", "high_micro"))
        lines.extend((
            f"Наибольший модуль самой разности составляет {usd(max(abs(low), abs(high)), 6)} USD. "
            f"Он отмечен для {widest['pair']} на {widest['date']} при "
            f"v = {int(abs(widest['gap_v1_micro']) >= abs(widest['gap_v0_micro']))}", "",
        ))
    if f["leader_changes"]:
        lines.extend((
            "### Порядок трех книг при одном и том же v", "",
            "Точные точки равенства делят отрезок на интервалы постоянного порядка. Границы, "
            "на которых возможна ничья, проверены отдельно. Порядки ниже перечислены "
            "по возрастанию v на открытых интервалах", "",
            *_table(("Дата", "Порядки", "Лидеры"),
                    ((a["date"], " → ".join(row["order"] for row in common
                                             if row["date"] == a["date"] and row["interval_type"] == "OPEN"),
                      " → ".join(a["leaders"])) for a in f["leader_changes"])),
            "В январе 2020 года равенство B и H меняет лидера, а следующее пересечение меняет "
            "порядок двух остальных книг. В июле сначала меняются места B и H, пока M остается "
            "лидером, затем равенство H и M меняет лидера. В обе даты общий v ограничивает "
            "достижимые порядки", "",
        ))
    lines.extend((
        "Все величины относятся к отдельным условным оценкам на сохраненных книгах США. "
        "Фактические продажи, даты поступления выплат, свободные деньги, строгий допуск S01 "
        "и годовой сценарный риск остаются UNKNOWN", "",
        "[Три стадии на конец года](stages.csv)", "",
        "[Пороги учета прав по датам и парам](claims.csv)", "",
    ))
    if orders:
        lines.extend(("[Порядок пар по денежным стадиям](stage_order.csv)", ""))
    if common:
        lines.extend(("[Интервалы и граничные порядки трех книг](common_orders.csv)", ""))
    if issues:
        lines.extend(("### Открытые проверки", "",
                      *(f"- {i['status']} - {i.get('key', i.get('table', ''))} - {i['reason']}" for i in issues), ""))
    return "\n".join(lines)
