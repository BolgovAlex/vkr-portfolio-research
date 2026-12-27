"""Фрагмент главы о датированном доступе к отметкам и календарю."""

from source import YEARS


def num(value):
    return f"{value:,}".replace(",", " ")


def statuses(counts):
    return " / ".join(num(counts[status]) for status in ("OK", "UNKNOWN", "STOP"))


def section(summary):
    if summary["status"] != "OK":
        issue = summary["issue"]
        return (
            "# Датированный доступ к данным счета\n\n"
            f"Статус {issue['status']} по ключу {issue['key']}. "
            f"Зависимая часть {issue['scope']}. Причина {issue['reason']}\n"
        )

    stat_rows = []
    for year in YEARS:
        for phase, name in (("signal", "сигнал"), ("daily", "закрытие")):
            row = summary["request_stats"][year][phase]
            stat_rows.append(
                f"| {year} | {name} | {num(row['requests'])} | {num(row['requested'])} | "
                f"{num(row['unknown_prices'])} | {num(row['active_unknown_prices'])} | "
                f"{statuses(row['all_scope'])} | {statuses(row['active_scope'])} |"
            )
    gap = summary["historical_scope_gap_example"]["request"]
    affected = summary["historical_scope_gap_example"]["affected"]
    sample = summary["next_window_example"]
    shift = summary["calendar_divergence_example"]
    outside = [
        f"| {row['year']} | {row['date']} | {row['settlement_date']} | "
        f"{row['available_open_status']} | {summary['calendar_last_date'][row['year']]} |"
        for row in summary["settlement_boundary_examples"]
    ]
    n_signal, n_daily = summary["signal_requests"], summary["daily_requests"]
    n_active_marks = sum(row['signal']['active_requested'] for row in summary['request_stats'].values())
    n_mark_gaps = sum(row["signal"]["unknown_prices"] for row in summary["request_stats"].values())
    n_day_gaps = sum(row["daily"]["unknown_prices"] for row in summary["request_stats"].values())
    n_event_stops = sum(row["daily"]["event_stop_keys"] for row in summary["request_stats"].values())
    active_stops = summary["daily_status_active"]["STOP"]
    full_stops = summary["daily_status_all"]["STOP"]
    return rf"""# Датированный доступ к данным счета

Для трех раздельных стартов 2019-2021 годов проверяем, какие отметки, указатели событий и расчетные даты доступны в каждом срезе. Выполнено {n_signal} сигнальных и {n_daily} дневных запросов к условной панели на данных разработки США. Сигнальный запрос читает отметки своего сигнала. Дневной запрос читает закрытие указанной сессии и ее индекс событий в окне $(s_i,s_{{i+1}}]$. У последнего окна правая граница совпадает с концом своего старта

На {sample['closing_day']} дневное закрытие еще принадлежит сигналу {sample['daily_owner']}. На той же дате отдельно выдаются отметки сигнала {sample['new_signal']}. На следующей сессии {sample['following_trade']} запрос закрытия уже относится к сигналу {sample['following_owner']}. Текущий состав определяется на сигнале и дополняется только ранее активными выпусками того же старта. Календарная дата следующей сессии известна заранее и может быть возвращена без ее цены

## Покрытие по обязательному списку

В двух правых столбцах приведено число запросов со статусами OK / UNKNOWN / STOP. Приоритет STOP выше UNKNOWN. Доступность расчета T+2 вынесена отдельно от цены и событий. Пропущенная цена считается UNKNOWN. Неподдержанное событие останавливает зависимую операцию по своему ключу

| Старт | Фаза | Запросы | Всего ключей | Цены UNKNOWN | Из них активные | Текущие и прежние | Только текущие |
|---|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(stat_rows)}

На сигналах все {n_active_marks} отметок текущих выпусков доступны условно. В накопленном списке {n_mark_gaps} пропущенных сигнальных отметок. Например, на {gap['signal']} для текущих {gap['active_requested']} выпусков статус OK, а запрос всех {gap['requested']} ключей имеет статус UNKNOWN из-за {gap['unknown_prices']} исторических отметок. У {affected['security_id']} причина {affected['reason']}. В дневных ценах пропущено {n_day_gaps} значение. По {n_event_stops} ключам неподдержанные события дают STOP на {full_stops} сессиях полного списка. При выборе текущих выпусков STOP остается на {active_stops} сессиях. Цена и событие по одному ключу учитываются раздельно, поэтому неизвестная цена сохранена даже при STOP запроса

## Продажа и T+2

Пусть $R(d)$ и $T(d)$ - признаки расчетного и торгового дня. Для сделки на $t$ срок $S_2(t)$ равен второму $d>t$ с $R(d)=1$. Дата доступности выручки задана как $\min\{{a>S_2(t):T(a)=1\}}$ внутри того же старта. Используем порядок выданных календарных строк и строгое неравенство на обеих стадиях

На {summary['calendar_mode_differences']} датах признаки торговли и расчета расходятся, поэтому для {summary['settlement_different_from_second_trading']} дат второй расчетный день отличается от второго торгового. Например, для {shift['date']} второй торговый день - {shift['second_trading_date']}, расчет - {shift['settlement_date']}, доступность по условному правилу - на открытии {shift['available_open']}. Для {summary['settlement_outside']} дат у границ стартов не хватает второго расчетного дня внутри соответствующего старта. Еще в {summary['availability_outside_with_known_settlement']} случаях расчет известен, но следующая торговая сессия выходит за границу

| Старт | Дата условной продажи | T+2 внутри старта | Открытие | Последняя дата |
|---|---|---|---|---|
{chr(10).join(outside)}

Для каждой пары старт и фаза физически удалены строки будущих отметок, состава, дневных цен и событий при сохранении объявленного календаря. Все {summary['physical_prefix_matches']} проверенных ответов побайтно совпали. В {summary['current_or_invalid_key_checks']} проверках текущих и ошибочных ключей пропуск обязательной отметки дал UNKNOWN, несовпадение индекса события или состава дало STOP, запрос с неверным годом или устаревшим окном остановлен до выдачи цены

Результат показывает покрытие и причинную датировку статического условного входа. Применимость к самостоятельному счету зависит от его обязательных выпусков и событий. Реальное исполнение и доступность выручки остаются UNKNOWN
"""
