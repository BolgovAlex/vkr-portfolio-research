"""Числа и формулы для фрагмента ВКР"""

from fractions import Fraction


def shown(value, digits: int = 6) -> str:
    if value in ("", None):
        return "UNKNOWN"
    return format(Fraction(value), f",.{digits}f").replace(",", " ").replace(".", ",")


def usd(value, digits: int = 6) -> str:
    return shown(Fraction(value) / 1_000_000, digits) if value not in ("", None) else "UNKNOWN"


def dollar(row, key, digits: int = 6) -> str:
    return usd(row.get(key), digits)


def side_table(rows: list[dict]) -> str:
    lines = [
        "| Сторона | Исполнений | Непрерывный сдвиг, USD | Надбавка тика, USD | Ценовой расход, USD | Изменение комиссии, USD | Диапазон сдвига, б.п. |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        label = "Покупки" if row["side"] == "BUY" else "Продажи"
        prices = " | ".join(dollar(row, key) for key in ("base_continuous_slip_micro", "base_tick_extra_micro",
                                                       "base_slip_micro", "base_fee_delta_micro"))
        movement = f"{shown(row['min_effective_bp_q'], 6)} - {shown(row['max_effective_bp_q'], 6)}"
        lines.append(f"| {label} | {row['recorded_executions']} | {prices} | {movement} |")
    return "\n".join(lines)


def probe_table(rows: list[dict]) -> str:
    table = [
        "| Книга | Цена C → P, центов | Лимит покупки, центов | Акций в базе / пробе | Механический эффект, микро-USD | Прямой расход пробной сделки, микро-USD | В том числе округление, микро-USD |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        if row["status"] != "OK":
            table.append(f"| {row['model']} | {row['status']} | | | | | |")
            continue
        table.append(
            f"| {row['model']} | {row['close_cents']} → {row['price_cents']} | {row['limit_cents']} | "
            f"{row['base_qty']} / {row['changed_qty']} | {row['mechanical_effect_micro']} | "
            f"{row['slip_micro']} | {row['tick_extra_micro']} |"
        )
    return "\n".join(table)


def example(summary: dict) -> str:
    cases = {r["case"]: r for r in summary["close_cases"]}
    refused = cases.get("REQUIRED_SALE_REFUSED")
    touch = cases.get("REQUIRED_SALE_TOUCH")
    if refused is None or touch is None or refused["status"] != "OK" or touch["status"] != "OK":
        return "Изолированные пробы выхода размечены по доступности данных в таблице"
    return (
        f"В пробе обязательного выхода при C = {refused['close_cents']} и лимите {refused['limit_cents']} "
        f"центов цена P = {refused['price_cents']} центов. Условное исполнение равно нулю, комиссия равна нулю, "
        f"исходная отметка в {refused['returned_mark_cents']} цент передается для оценки сохраненной позиции. "
        "Признак обязательного выхода сохраняется для блокировки следующего решения. "
        f"На тех же {abs(refused['requested'])} акциях механическая поправка дала бы ценовой расход "
        f"{dollar(refused, 'slip_if_filled_micro')} USD и изменение комиссии "
        f"{dollar(refused, 'fee_delta_if_filled_micro')} USD. Прямой расход отказа равен нулю. "
        f"При лимите {touch['limit_cents']} центов цена касается границы, продаются {abs(touch['filled'])} акций. "
        f"Дата доступности выручки по учебному календарю - {touch['release']}. "
        "Если требуемая отметка позиции отсутствует, операция возвращает UNKNOWN. "
        "Если неблагоприятная цена неположительна, операция возвращает STOP"
    )


def section(summary: dict) -> str:
    totals = summary["mechanical_totals"]
    largest = summary["biggest_rounding_packet"]
    ratio = totals["rounding_share_q"]
    pct = shown(Fraction(ratio) * 100, 4) if ratio else "UNKNOWN"
    packet = (
        "Наибольшая надбавка по пакетам имеет статус UNKNOWN"
        if largest is None else
        f"Наибольшая надбавка от округления - {dollar(largest, 'base_tick_extra_micro')} USD у "
        f"{largest['model']} на закрытии {largest['date']} после сигнала {largest['signal']}. "
        f"Непрерывная часть там равна {dollar(largest, 'base_continuous_slip_micro')} USD, "
        f"полный ценовой расход - {dollar(largest, 'base_slip_micro')} USD"
    )
    return rf"""## Выполнение лимитной заявки по цене, отличной от отметки

Как меняются издержки фиксированного количества и проверка лимита при неблагоприятном смещении цены на 10 б.п.? На учебном закрытии $C$ задана в центах. Для покупки знак $s=+1$, для продажи $s=-1$. Цена сделки $P=C+s\lceil C/1000\rceil$. Комиссия остается 3 б.п. от абсолютного номинала исполненного количества по $P$. Исходная $C$ используется для оценки остатка. Для подписанного исполнения $q$ ценовой расход равен $q(P-C)\times 10\,000$ в микро-USD, непрерывная часть равна $10|q|C$ микро-USD. Разность двух величин выделяет эффект округления

При целом лимите $L$ округленная вверх цена покупки удовлетворяет $\lceil P_0\rceil\le L$ тогда и только тогда, когда непрерывная цена $P_0\le L$. Для продажи равносильны $\lfloor P_0\rfloor\ge L$ и $P_0\ge L$. Поэтому при одном пакете и положительных ценах проверка лимита совпадает для непрерывного и округленного сдвига. Округление меняет цену и сумму исполнения внутри допустимой области. Например, на отметке 1 000 центов сдвиг составляет один цент или 10 б.п., на отметке 1 001 цент он составляет два цента или около 19,980 б.п.

### Механическая оценка фиксированных исполнений

На {totals['recorded_executions']} записанных учебных исполнениях из {summary['available_books']} отдельных счетов за два старта 2019 и 2021 годов непрерывная часть стоит {dollar(totals, 'base_continuous_slip_micro')} USD. Округление добавляет {dollar(totals, 'base_tick_extra_micro')} USD, или {pct}% ценового расхода в {dollar(totals, 'base_slip_micro')} USD. Комиссии меняются на {dollar(totals, 'base_fee_delta_micro')} USD. Механический эффект на капитал после этих двух расходов равен {dollar(totals, 'mechanical_effect_micro')} USD. Число исполнений базы, у которых рассчитанная цена выходит за лимит, равно {totals['limit_conflicts']}

{side_table(summary['sides'])}

При покупке цена выше и комиссия растет. При продаже цена снижается и комиссия уменьшается. {packet}. Эти суммы описывают фиксированные исполнения на сохраненных датах. Годы и счета остаются независимыми. [Расчет по книгам](mechanical_books.csv), [по заявкам](mechanical_orders.csv), [по пакетам](mechanical_packets.csv)

### Отдельная проба исполнения и прямого расхода

{example(summary)}

Три пары однодневных записей ниже показывают, как измененное исполнение отделяется от механической оценки. Для B цена покупки в пробе выше лимита, поэтому механический расход по старым количествам положителен при нулевом прямом расходе по новой записи. H касается лимита, M исполняется со сдвигом ровно 10 б.п.

{probe_table(summary['isolated_impact'])}

Механический эффект равен минус ценовому расходу на исходных количествах минус изменение их комиссии. Прямой расход считается на исполненных количествах новой записи. Сравнение готовых счетов ограничено последним общим подтвержденным закрытием. При отсутствии общего перехода результат UNKNOWN. [Пробы закрытия](close_probes.csv), [пробы разбора](impact_probes.csv)

Числа получены на учебной базе и независимых коротких пробах. Результат адаптивного пути остается UNKNOWN до совместной сборки. Фактическое рыночное исполнение и годовой риск из этих расчетов неизвестны
"""
