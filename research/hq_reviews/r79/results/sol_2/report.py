"""Текст для рукописи по календарю отметок и условным выходам."""

from fractions import Fraction

from inputs import YEARS


def num(value):
    return f"{value:,}".replace(",", " ")


def pct(numerator, denominator):
    if not denominator:
        return "н/д"
    amount = round(Fraction(numerator * 10_000, denominator))
    return f"{amount // 100},{amount % 100:02d}%"


def successful_section(summary):
    by_close = summary["key_counts"]["closes"]
    all_closes = by_close["all"]
    signal_scope = summary["key_counts"]["signals"]["all"]
    next_scope = summary["key_counts"]["following_execution_sessions"]["all"]
    totals = summary["exit_counts"]["all"]

    def key_row(label, row):
        fields = (
            "sessions", "active_keys", "cumulative_keys", "legacy_pre_or_post_keys",
            "legacy_pre_or_post_extra_vs_active", "legacy_pre_or_post_extra_vs_cumulative",
        )
        return f"| {label} | " + " | ".join(num(row[field]) for field in fields) + " |"

    key_lines = [key_row(year, by_close[year]) for year in YEARS] + [
        key_row("Все закрытия", all_closes),
        key_row("Только даты сигналов", signal_scope),
        key_row("Только следующие сессии", next_scope),
    ]

    exits_lines = []
    for year in (*YEARS, "all"):
        row = summary["exit_counts"][year]
        fields = (
            "transitions", "dropped_signal_security", "dropped_held_in_at_least_one_book",
            "held_book_security_cases", "submitted_full", "recorded_full", "next_close_STOP", "right_censored",
        )
        label = "Всего" if year == "all" else year
        exits_lines.append(f"| {label} | " + " | ".join(num(row[field]) for field in fields) + " |")

    day = summary["signal_with_most_legacy_close_extras"]
    example = summary["exit_at_example_signal"]
    example_text = ""
    if day is not None:
        example_text = (
            f"На сигнале {day['signal']} текущий список содержал {day['active_keys']} выпусков, "
            f"в старых книгах в совокупности было {day['legacy_post_keys']} выпусков с положительным остатком. "
            f"Из них {day['legacy_post_extra_vs_active']} оказались вне текущего списка. "
            f"Для сочетания текущего списка со старыми остатками на этом закрытии требовалось "
            f"{day['active_plus_legacy_pre_or_post_keys']} отметки. Число выпусков в накопленном списке равнялось {day['cumulative_keys']}"
        )
        if example is not None:
            example_text += (
                f". В книге {example['model']} на этом сигнале было {example['signal_held']} акций "
                f"{example['security_id']}. На {example['next_session']} сохранены подача "
                f"{example['archived_sent']} акций, условное исполнение {example['archived_confirmed_fill']} "
                f"и конечный остаток {example['next_post']}"
            )

    return rf"""# Календарь отметок и выход при смене активного состава

Проверяем, какие отметки потребовались бы для передачи учета на три отдельных старта США 2019-2021 годов. Использованы готовые списки и условный регистр прежних книг H, B и M. На каждом старте {summary['signal_rows'] // len(YEARS)} сигналов, счет начинается без акций на 31 декабря предыдущего года. Единица объема запроса - уникальный ключ год, сессия, выпуск. Суммы по нескольким книгам в одном ключе не складываются

## Что входит в запрос на закрытие

Пусть $A_s$ - активный список сигнала $s$ и $s(t)$ - последний известный сигнал к закрытию $t$. Активный запрос использует $A_{{s(t)}}$, накопленный - $U_t=\bigcup_{{s\le s(t)}}A_s$ внутри одного старта. На сессии сигнала новый список используется для отметок этого закрытия после его формирования. До закрытия доступны списки прежних сигналов. Дата следующей сессии берется из календаря, выпуск из будущего списка до его сигнала не добавляется

Для сверки отдельно используем $Q_t^-$ и $Q_t^+$ - объединения выпусков с положительным остатком до и после сделок в трех старых книгах. Закрытие счета требует $Q_t^+$, а проверка уже имеющихся позиций и их возможного выхода использует также $Q_t^-$. Дополнительные по отношению к активному запросу ключи равны $(Q_t^-\cup Q_t^+)\setminus A_{{s(t)}}$. Объем каждого запроса - сумма размеров множества по сессиям

| Срез | Сессии | Активные ключи | Накопленные ключи | Старый остаток до или после | Дополнительно к активным | Вне накопленного |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(key_lines)}

Активный запрос покрывает {num(all_closes['legacy_pre_or_post_keys'] - all_closes['legacy_pre_or_post_extra_vs_active'])} из {num(all_closes['legacy_pre_or_post_keys'])} архивных ключей до или после сделки, или {pct(all_closes['legacy_pre_or_post_keys'] - all_closes['legacy_pre_or_post_extra_vs_active'], all_closes['legacy_pre_or_post_keys'])}. Для одних закрытых остатков покрытие составляет {num(all_closes['legacy_post_keys'] - all_closes['legacy_post_extra_vs_active'])} из {num(all_closes['legacy_post_keys'])}, или {pct(all_closes['legacy_post_keys'] - all_closes['legacy_post_extra_vs_active'], all_closes['legacy_post_keys'])}. Накопленный запрос включает весь наблюдавшийся набор остатков. Его дополнительный объем относительно активного запроса составляет {num(all_closes['historical_extra_keys'])} ключей

Из {num(all_closes['legacy_pre_or_post_extra_vs_active'])} пропусков активного запроса {num(signal_scope['legacy_pre_or_post_extra_vs_active'])} приходятся на закрытия сигналов и {num(next_scope['legacy_pre_or_post_extra_vs_active'])} на позицию перед сделками следующей сессии. На сигналах {num(signal_scope['active_without_legacy_holdings'])} из {num(signal_scope['active_keys'])} активных ключей отсутствуют даже в объединении наблюдавшихся остатков. Список реализованных позиций поэтому годится для проверки нагрузки старого счета, а новый выбор долей требует отметок для всех кандидатов

## Что произошло с выбывшими выпусками

У соседних сигналов сравниваем разность $A_{{s-1}}\setminus A_s$. Для каждой книги проверяем положительное количество $q_s$ на закрытии сигнала и условие полного выхода: подача и подтвержденное условное исполнение на следующей сессии равны $-q_s$, остаток после нее равен нулю. Длительность считаем от сигнала до первого закрытия с нулевым остатком в торговых переходах. Если остаток положителен до конца выданного старта, срок цензурирован справа

| Старт | Переходы составов | Выбытия по сигналу и выпуску | С остатком хотя бы в одной книге | Случаи книга и выпуск | Полные подачи | Полные исполнения | STOP проверки выхода | Цензурированы |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(exits_lines)}

Все {totals['held_book_security_cases']} положительных остатков в архиве закрылись за один переход, в первый день после сигнала. Наблюдавшихся случаев с положительным остатком после этой сессии и случаев правого цензурирования нет

{example_text}

Календарь хранит {summary['session_calendar_rows']} строк сессий и ссылки на {summary['distinct_sets']} различных множеств выпусков. Список активных, накопленный список и проверочные остатки разделены по времени доступности. Полнота покрытия относится к ключам выданного регистра. Наличие первичных отметок, время их доступности и фактические исполнения остаются UNKNOWN
"""


def section(summary):
    if summary["status"] == "OK":
        return successful_section(summary)
    issue = summary["issue"]
    return (
        "# Календарь отметок и выход при смене активного состава\n\n"
        f"Статус {issue['status']} по ключу {issue['key']}. "
        f"Зависимая часть {issue['scope']}. Причина {issue['reason']}\n"
    )
