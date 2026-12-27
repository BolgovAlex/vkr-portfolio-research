"""Фрагмент рукописи по фактам из выданных журналов"""

from decimal import Decimal, localcontext
from fractions import Fraction

from positions import MODELS


def number(value, places=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 50
        text = f"{Decimal(value.numerator) / Decimal(value.denominator):,.{places}f}"
    return text.replace(",", " ").replace(".", ",")


def usd(micro, places=2):
    return number(Fraction(micro) / 1_000_000, places)


def paired_values(before, after, key):
    return f"{before[key]} / {after[key]}"


def history_table(histories):
    rows = []
    for item in histories:
        first, *later = item["filled_changes"]
        subsequent = ", ".join(f"{row['date']} {row['filled']:+d} → {row['held_after']}" for row in later) or "сохранялось"
        terminal = item["signal_history"][-1]
        before, after = terminal["before"], terminal["after"]
        rows.append(f"| {item['regime']} {item['model']} | {item['security_id']} | {first['date']} +{first['filled']} "
                    f"| {subsequent} | {paired_values(before, after, 'shares')} "
                    f"| {number(before['weight_bp'])} / {number(after['weight_bp'])} |")
    return "\n".join(rows)


def section(summary, histories, stops):
    april = summary["april"]
    m = april["books"]["M"]
    opening = next(item["filled_changes"][0] for item in histories if item["regime"] == april["regime"])
    ordinary = next(row for item in histories if item["model"] == "B"
                    for row in item["filled_changes"] if row["filled"] < 0 and not row["required_exit"])
    gap = april["limit_cents"] - april["execution_cents"]
    gap_bp = Fraction(10_000 * gap, april["mark_cents"])
    april_rows, refusal_rows, aggregate_rows = [], [], []
    for model in MODELS:
        row = april["books"][model]
        before, after = row["before"], row["after"]
        submitted = row["ordered_change"]
        april_rows.append(
            f"| {model} | {paired_values(before, after, 'shares')} | {submitted if submitted is not None else 'нет заявки'} "
            f"| {number(before['weight_bp'])} / {number(after['weight_bp'])} "
            f"| {usd(row['book_turnover_before_day_micro'])} / {usd(row['book_turnover_day_micro'])} "
            f"| {row['required_filled_in_window']} / {row['required_refused_in_window']} |"
        )
    for row in stops:
        counts = " / ".join(str(row["books"][model]["before"]["shares"]) for model in MODELS)
        refused = ", ".join(row["refused_models"])
        refusal_rows.append(f"| {row['regime']} | {row['signal']} / {row['date']} | {row['security_id']} | {counts} | {refused} |")
    for row in summary["common_by_regime"]:
        sets = row["by_obligated_models"]
        shared_all = sets.get("HBM", 0)
        shared_two = sum(count for key, count in sets.items() if len(key) == 2)
        single = sum(count for key, count in sets.items() if len(key) == 1)
        aggregate_rows.append(
            f"| {row['regime']} | {row['last_common']} | {row['same_active_signals']}/{row['common_signals']} "
            f"| {shared_all} / {shared_two} / {single} | {row['filled_orders']} / {row['refused_orders']} |"
        )
    april_table = "\n".join(april_rows)
    refusal_table = "\n".join(refusal_rows)
    aggregate_table = "\n".join(aggregate_rows)
    histories_table = history_table(histories)
    before, after = m["before"], m["after"]
    common = summary["common_by_regime"]
    common_signals = sum(row["common_signals"] for row in common)
    groups = summary["refused_keys_by_models"]

    return f"""# Обязательные выходы и границы годового сравнения

На условных данных разработки США правила М04 требовали закрывать позиции по выпускам вне активного состава. Заявка имела защитный лимит и могла исполниться на одном следующем закрытии. После {summary['budget']['commands']} команд {summary['local_stops']} путей остановились на обязательных выходах, до 30 декабря 2020 года дошли {summary['complete_paths']} из {len(summary['paths'])}

## Как возникли позиции, которые пришлось закрывать

Для выпуска i на дате d восстановлено равенство qᵢ,d = qᵢ,d−1 + fᵢ,d, где f - исполненное количество со знаком. Начальный остаток равен нулю. Первую покупку и последующие изменения подтверждают исполнения и собственные закрытия. Оборот выпуска равен Σ |fᵢ,d| pᵢ,d по ценам состоявшихся исполнений. Вес в б.п. равен 10 000 × (qᵢ,d × отметкаᵢ,d) / NAV_d на соответствующем собственном закрытии

| Режим и книга | Выпуск | Первое исполнение, акции | Дальнейшие изменения остатка | Акций до / после отказа | Доля до / после, б.п. |
|---|---|---|---|---:|---:|
{histories_table}

Во всех {summary['refused_position_count']} строках на последнем сигнале у выпуска явно стоит active=0, а пакет содержит цель 0 с правилом CELL. Основание обязательного выхода выражает отдельный флаг required_exit. Например, в B по сигналу {ordinary['signal']} активная позиция сократилась с {ordinary['held_before']} акций до {ordinary['held_after']} по обычной заявке к цели {ordinary['target_shares']}. После отказа обязательная заявка имеет нулевое исполнение и нулевой оборот по выпуску. Продажи и покупки других бумаг в том же пакете сохраняют свой исполненный оборот

## Режим 2, сигнал 31 марта и закрытие 1 апреля

M впервые купил {opening['filled']} акции {april['security_id']} на закрытии {opening['date']}. Пакет сохраняет цель {opening['target_shares']} по правилу {opening['target_rule']}, заявку на {opening['ordered_change']} и исполнение на {opening['filled']}. Оборот по выпуску к сигналу составил {usd(m['issue_turnover_to_signal_micro'])} USD. На 31 марта осталось {before['shares']} акции стоимостью {usd(before['value_micro'])} USD. Обязательная продажа по лимиту {number(Fraction(april['limit_cents'], 100))} USD встретила условную цену {number(Fraction(april['execution_cents'], 100))} USD, разрыв составил {gap} центов или {number(gap_bp)} б.п. от сигнальной отметки {number(Fraction(april['mark_cents'], 100))} USD. На следующем закрытии те же акции учтены на {usd(after['value_micro'])} USD, исполненный оборот выпуска равен {usd(m['issue_turnover_micro'])} USD. NAV {usd(after['nav_micro'], 6)} USD относится к этому закрытию

| Книга | Акций до / после | Заявка по выпуску, акции | Доля до / после, б.п. | Оборот счета до даты / за день, USD | Обязательные продажи исполнены / отказаны в пакете |
|---|---:|---|---:|---:|---:|
{april_table}

Список из 16 активных выпусков совпал у H, B и M. В H и B по этому выпуску отсутствуют строки удержания и цели, нулевой остаток подтверждается собственными счетами. По нему у обеих книг отсутствовала заявка. В других выпусках H исполнил {april['books']['H']['required_filled_in_window']} обязательных продаж, B исполнил {april['books']['B']['required_filled_in_window']}. В M исполнены {m['required_filled_in_window']} обязательных продаж, блокировка относится к указанным двум акциям

## Общие и отличающиеся выходы

Ключ сравнения фиксирует режим, сигнал, дату исполнения и выпуск. На {common_signals} сопоставимом сигнале проверены явно отмеченные активные списки и списки прогноза каждой из трех книг. Последнее общее закрытие включает сохраненную оценку в день отказа

| Режим | Последнее общее закрытие | Совпавшие активные списки | Ключей с обязательной заявкой у трех / двух / одной книги | Строк исполнения / отказа в книгах |
|---|---|---:|---:|---:|
{aggregate_table}

| Режим | Сигнал / закрытие | Выпуск | Остаток H / B / M на сигнале | Отказ у книг |
|---|---|---|---:|---|
{refusal_table}

{summary['refused_position_count']} строк отказа соответствуют {summary['refused_key_count']} ключам. Из них {groups['HBM']} общих для всех трех книг, {groups['HM']} общих для H и M и {groups['M']} относится только к M. Для повторяющихся отказов по одному ключу совпадают отметка сигнала, лимит и условная цена исполнения. Разные книги имеют разные количества при одном сценарном наблюдении цены. Три режима построены на одном календаре разработки. Частоты отказов описывают работу правил опыта в этих сценариях

У M и H в режимах 0 и 1 совпали заблокированные выпуски. Отдельная остановка M в режиме 2 связана с собственной ранее купленной позицией при общем активном списке. На {summary['common_last_all']} у всех девяти книг есть проверенное закрытие. Годовой исход H и B наблюдается только в режиме 2 с массой {summary['annual_risk']['H']['complete_mass']} у каждой книги. Ненаблюдаемая масса составляет {summary['annual_risk']['H']['missing_mass']} у H и B и {summary['annual_risk']['M']['missing_mass']} у M. Эта масса у каждой книги превышает 5% и может содержать весь хвост потерь. Годовой риск остается UNKNOWN. Вывод об обязательных выходах относится к заданным условным ценам, сохраненным позициям и регламенту одной попытки
"""
