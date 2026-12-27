"""Фрагмент ВКР с точной денежной границей и проверкой состояний права"""

from decimal import Decimal as D


def usd(micro):
    integer, fraction = divmod(abs(micro), 1_000_000)
    tail = f"{fraction:06d}".rstrip("0").ljust(2, "0")
    head = f"{integer:,}".replace(",", " ")
    return f"{'-' if micro < 0 else ''}{head},{tail}"


def percent(micro, capital):
    return format(D(100) * D(micro) / D(capital), "f").replace(".", ",")


def section(report, tables):
    capital = report["capital_micro"]
    funding = {(r["case"], r["bp"], r["state"]): r for r in tables["funding"]}
    cap_rows = {r["bp"]: r for r in tables["intervals"] if r["lot_boundary"] == 10}
    common = funding["COMMON", 10, "OPEN"]
    both = funding["BOTH_RESPOND", 10, "OPEN"]
    both_min_pay = {bp: 5 * funding["BOTH_RESPOND", bp, "OPEN"]["unit_reserve_micro"] - both["free_before_payment_micro"]
                    for bp in (3, 10)}
    joint = next(r for r in tables["shared_intervals"] if r["lot_boundary"] == 5)
    rights = {r["case"]: r for r in tables["rights"] if r["bp"] == 3}
    earned = rights["HELD_BEFORE_ORIGIN_SOLD_AT_CLOSE"]
    paid = rights["PAYMENT_CLOSE_AFTER_SALE"]
    ledger = {r["case"]: r for r in tables["ledger"]}
    duplicate = ledger["DOUBLE_COUNTED_PAYMENT"]
    missing = ledger["MISSING_AVAILABILITY"]
    lines = [
        "## Как момент доступности выплаты меняет число лотов до подачи",
        "",
        "В изолированном вымышленном примере сравниваются ставки 3 и 10 б.п. для одной покупки. Цель фиксирована "
        "на 10 акциях, отметка 100 USD, верхний лимит 105 USD и встречной продажи нет. Импортированы отдельно "
        "две проверенные сборки. Из каждой использованы функция дивидендного права R58 и формулы лимита и "
        "резерва одной акции. Приведенные количества выражают обеспеченность деньгами до исполнения",
        "",
        f"В обеих сборках пять вымышленных акций, приобретенных до отсечки {earned['date']}, дают "
        f"{usd(earned['earned_micro'])} USD по 0,11 USD на акцию. Продажа всех пяти после возникновения права "
        f"сохраняет сумму до модельного погашения на закрытии {paid['model_credit_close']}. Покупка пяти на "
        "закрытии самой отсечки дает нулевую сумму для этого события. При явной нулевой сумме на акцию исходный "
        "модуль сохраняет нулевую запись. Пропуск покрытия или суммы при положительном остатке дает UNKNOWN, "
        "повтор события дает STOP. Выплата на закрытии не финансирует подачу, которая уже произошла в этой сессии. "
        "Модельное погашение еще не устанавливает фактическую доступность",
        "",
        "Пусть `L` - верхний лимит в центах, `b` - тариф в б.п., `u_b = L(10000+b)` - резерв одной акции "
        "в микродолларах. Свободная касса `C` исключает проверяемую выплату `D`. Для OPEN и PAID_LOCKED в "
        "подачу идет `C`, для AVAILABLE идет `C+D`. Максимальное обеспеченное количество при цели `Q` равно "
        "`min(Q, floor(cash/u_b))`. Изменение тарифа сдвигает денежные границы до исполнения и до списания комиссии",
        "",
        "Задержка меняет возможность купить как минимум `k` акций тогда и только тогда, когда "
        "`C < k u_b ≤ C+D` и `1 ≤ k ≤ Q`. При данной выплате точный интервал кассы равен "
        "`[max(0, k u_b − D), k u_b)`. При данной кассе ниже порога нужна выплата `D ≥ k u_b − C`. "
        "Для исходного количества `m < Q` касса лежит в `[m u_b, (m+1)u_b)`. Если после выплаты доступно "
        "ровно `n > m` акций и `n < Q`, сумма выплаты лежит в `[n u_b − C, (n+1)u_b − C)`. При `n = Q` "
        "верхней границы выплаты нет. В таблицах касание проверено точно, включая шаг в один микродоллар",
        "",
        f"Общая исходная касса {usd(common['free_before_payment_micro'])} USD. Выплата "
        f"{usd(common['right_micro'])} USD составляет {percent(common['right_micro'], capital)}% от иллюстративного "
        f"капитала {usd(capital)} USD. Ниже интервалы кассы, в которых именно эта выплата меняет возможность "
        "обеспечить все 10 акций. Нижняя граница включена, верхняя исключена",
        "",
        "| Ставка, б.п. | Резерв 10 акций, USD | Доля капитала, % | Интервал кассы, USD | OPEN | PAID_LOCKED | AVAILABLE |",
        "| ---: | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for bp, row in cap_rows.items():
        cap = row["reserve_k_micro"]
        counts = [funding["COMMON", bp, state]["affordable_lots"] for state in ("OPEN", "PAID_LOCKED", "AVAILABLE")]
        lines.append(f"| {bp} | {usd(cap)} | {percent(cap, capital)} | "
                     f"{usd(row['cash_min_inclusive_micro'])} ≤ C < {usd(row['cash_max_exclusive_micro'])} | "
                     f"{counts[0]} | {counts[1]} | {counts[2]} |")
    lines.extend([
        "",
        f"При общем векторе денег и выплаты наличие доступного платежа меняет число акций только при 10 б.п. "
        f"В этом случае {usd(common['right_micro'])} USD в точности закрывают нехватку. При выплате на один "
        "микродоллар меньше остается 9 акций. Для сравнения при той же выплате и кассе "
        f"{usd(both['free_before_payment_micro'])} USD обе ставки меняют количество с 4 до 5. Минимальные выплаты "
        f"для пятой акции при этой кассе равны {usd(both_min_pay[3])} и {usd(both_min_pay[10])} USD. Общий интервал "
        f"для перехода к пяти акциям задается неравенством {usd(joint['both_cash_min_inclusive_micro'])} ≤ C < "
        f"{usd(joint['both_cash_max_exclusive_micro'])} USD",
        "",
        "### Равенство NAV и денежная граница подачи",
        "",
        "Для одного уже начисленного права сумма свободной кассы, открытого требования и перечисленных пока "
        "недоступных денег равна `C+D` во всех трех состояниях. Другие активы фиксированы на одной сумме, поэтому "
        "корректный NAV в таблице равен иллюстративным 100 000 USD. "
        "Совпадение NAV при переходе из PAID_LOCKED в AVAILABLE сохраняет сумму счета и меняет структуру денег. "
        "PAID_LOCKED служит аналитической иллюстрацией между перечислением и разрешением тратить деньги",
        "",
        "| Состояние | Свободная касса, USD | Требование, USD | Перечислено и заблокировано, USD | NAV, USD | Лоты при 10 б.п. |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for state in ("OPEN", "PAID_LOCKED", "AVAILABLE"):
        row = ledger[state]
        lines.append(f"| {state} | {usd(row['cash_micro'])} | {usd(row['receivable_micro'])} | {usd(row['locked_micro'])} | "
                     f"{usd(row['shown_nav_micro'])} | {row['affordable_lots']} |")
    lines.extend([
        "",
        f"Если в исходную кассу ошибочно включить платеж и передать его еще раз как AVAILABLE, касса и NAV "
        f"завышаются на {usd(duplicate['component_error_micro'])} USD. Такой двойной учет нарушает тождество с "
        "первоначальными `C+D`. Другая ошибка - записать пока заблокированный платеж в доступную кассу. NAV тогда "
        "совпадает с корректным, хотя из кассы ошибочно следует возможность подать все 10 акций. "
        f"Без статуса расходуемости точное количество при 10 б.п. UNKNOWN, допустимый диапазон "
        f"от {missing['min_affordable_lots_if_state_missing']} до {missing['max_affordable_lots_if_state_missing']} акций",
        "",
        "Для подтверждения фазы по реальному счету нужны запись о зачислении и свидетельство, что сумма вошла в "
        "доступную кассу до подачи. Примеры доказывают механизм денежного ограничения при фиксированной цели. "
        "Оценка частоты этого эффекта на рынке и результат годового расчета остаются UNKNOWN. Годовой допуск NOT_GRANTED",
        "",
    ])
    return "\n".join(lines)
