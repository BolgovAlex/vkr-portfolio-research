"""Сводки сравнения CTA и фрагмент рукописи R87"""

from collections import Counter
from fractions import Fraction

from analysis import key, number


BUCKETS = ("EXACT", "WITHIN_CENT", "CONFLICT", "NO_LINK", "STOP", "OTHER_UNKNOWN")
SCHEMAS = ("legacy", "pillar", "transition", "UNKNOWN")


def _cohort(rows):
    comparable = [row for row in rows if row["comparison"] in BUCKETS[:3]]
    absolute = [row["absolute_bp"] for row in comparable]
    buckets = Counter(row["bucket"] for row in rows)
    pass_keys = sum(row["receipt_status"] == "PASS" for row in rows)
    return {"keys": len(rows), "keys_on_parsed_dates": pass_keys, "comparable_keys": len(comparable),
            "buckets": {name: buckets[name] for name in BUCKETS},
            "reasons": dict(sorted(Counter(row["reason"] for row in rows if row["comparison"] in ("STOP", "UNKNOWN")).items())),
            "mean_abs_bp": number(sum(absolute, Fraction()) / len(absolute) if absolute else None),
            "max_abs_bp": number(max(absolute, default=None))}


def describe(matches, versions, files):
    by_focus = {"focus": _cohort([row for row in matches if row["focus"]]), "control": _cohort([row for row in matches if not row["focus"]])}
    by_year = {year: {"focus": _cohort([row for row in matches if row["year"] == year and row["focus"]]),
                      "control": _cohort([row for row in matches if row["year"] == year and not row["focus"]])}
               for year in sorted({row["year"] for row in matches})}
    by_schema = {schema: {"focus": _cohort([row for row in matches if row["schema"] == schema and row["focus"]]),
                          "control": _cohort([row for row in matches if row["schema"] == schema and not row["focus"]])}
                 for schema in SCHEMAS}
    parsed = [row for row in files if row["final_attempt"] and row["status"] == "OK"]
    stopped = [row for row in files if row["final_attempt"] and row["status"] == "STOP"]
    states = Counter(row["version_status"] for row in versions)
    used = Counter(row["used_in_pair"] for row in versions)
    witness = min((row for row in matches if row["focus"] and row["comparison"] == "EXACT"), key=key)
    lines = {row["line"]: row for row in versions if row["date"] == witness["date"] and row["symbol"] == witness["symbol"]}
    sample = {name: witness[name] for name in ("year", "signal", "date", "security_id", "symbol", "con_line", "part_line", "reference_cents",
                                               "comparison_usd", "schema", "reference_status", "venue_evidence")}
    sample["consolidated"] = lines[witness["con_line"]]
    sample["participant"] = lines[witness["part_line"]]
    sample["earliest_consolidated"] = next(row for row in lines.values() if row["kind"] == "cons" and row["version_iteration"] == 1)
    return {"cohorts": by_focus, "by_year": by_year, "by_schema": by_schema,
            "focus_by_r86_status": {status: _cohort([row for row in matches if row["focus"] and row["reference_status"] == status])
                                    for status in ("UNKNOWN", "CASH_ONLY")},
            "files": {"attempts": len(files), "parsed_dates": len(parsed), "stopped_dates": len(stopped),
                      "stop_reasons": dict(sorted(Counter(row["reason"] for row in stopped).items())),
                      "parsed_schemas": dict(sorted(Counter(row["schema"] for row in parsed).items())),
                      "stopped_by_year": dict(sorted(Counter(row["year"] for row in stopped).items()))},
            "versions": {"messages": len(versions), "date_symbol_keys": len({(row["date"], row["symbol"]) for row in versions}),
                         "by_version_status": dict(sorted(states.items())), "by_pair_use": dict(sorted(used.items()))},
            "venue_evidence": dict(sorted(Counter(row["venue_evidence"] for row in matches).items())), "witness": sample}


def section(report):
    groups = report["cohorts"]
    table_rows = []
    for name, title in (("focus", "Приоритетные"), ("control", "Контрольные")):
        group = groups[name]
        cells = " | ".join(str(group["buckets"][bucket]) for bucket in BUCKETS)
        table_rows.append(f"| {title} | {group['keys']} | {group['keys_on_parsed_dates']} | {cells} |")
    table = "\n".join(table_rows)
    witness = report["witness"]
    cons, part = witness["consolidated"], witness["participant"]
    files = report["files"]
    versions = report["versions"]
    total_stops = sum(group["buckets"]["STOP"] for group in groups.values())
    total_exact = sum(group["buckets"]["EXACT"] for group in groups.values())
    absent = groups["control"]["reasons"]["NO_EXACT_SYMBOL_IN_CTA_PROJECTION"]
    return f"""# Согласованность S04 с дневной сводкой CTA

Проверка охватывает 307 ключей на 19 сессиях 2019 и 2021 годов. На каждой дате взяты 16 активных выпусков, еще три ключа добавлены для выбывших выпусков. Кандидат S04 взят из R86 для 20 приоритетных закрытий, для 287 контролей использовано сохраненное закрытие R80. Сопоставление CTA выполняется по точной дате и полному символу из отметки сигнала

В контуре Legacy допустимы сеть A и суффикс пустой или XD. Совпадающие последние цены подтверждают согласованность консолидированного сообщения и участника NYSE. Площадка листинга в старой схеме остается `UNKNOWN`. Для Pillar и переходной схемы требуется также поле N или NYSE у консолидированной записи. В каждой паре выбираются последние сообщения по времени, числовым частям последовательности и номеру строки. Совместимость суффикса проверяется на последних версиях. У обеих записей требуются положительные цена и объем, пустой признак прежнего закрытия, равная цена и консолидированный объем не ниже объема участника

| Группа | Ключей | Даты с разобранным файлом, ключей | Точно | Ненулевая разность до цента | Больше цента | Нет связи | STOP | Другой UNKNOWN |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
{table}

У {total_exact} сопоставимых ключей разность S04 минус CTA равна 0 USD и 0 б.п. от CTA. Сравнение использует исходную долларовую точность CTA и целые центы S04. Например, для {witness['security_id']} ({witness['symbol']}) на {witness['date']} при сигнале {witness['signal']} сохраненный кандидат {witness['reference_cents']} центов совпадает с {witness['comparison_usd']} USD из CTA. Последние номера строк {cons['line']} и {part['line']}, объемы {cons['volume']} и {part['volume']} акций соответственно. Время в обоих сообщениях {cons['time'].strip('_')}. Ранняя консолидированная строка {witness['earliest_consolidated']['line']} содержит объем {witness['earliest_consolidated']['volume']}. Все {versions['messages']} сообщений сохранены, включая {versions['by_version_status'].get('SUPERSEDED', 0)} замененных версий

На {files['parsed_dates']} разбираемых датах получена проекция Pillar. Признак `HEADER_OR_SCHEMA` на {files['stopped_dates']} файлах затронул {total_stops} ключей, среди них 13 приоритетных. Техническая причина внутри заголовка или схемы по квитанциям остается `UNKNOWN`. На {absent} контрольных ключах с рабочим файлом и привязкой символа подходящее сообщение в проекции отсутствует. Для них требуется датированная принадлежность выпуска к площадке и ее официальное закрытие. Листинг, в том числе возможный Nasdaq, принадлежность класса акции, момент доступности файла и исполнения остаются `UNKNOWN`

Семь точных приоритетных совпадений дают независимое по источнику числовое свидетельство при условной привязке символа. Все семь относятся к 16 кандидатам со статусом `UNKNOWN` в R86. Для четырех условно допущенных `CASH_ONLY` файловая сверка остановилась. Неопределенность прав и исторической идентичности выпуска сохраняется. Все девять дат 2021 имеют технический `STOP`. Допуск к рыночному расчету `NOT_GRANTED`

[Правила сопоставления CTA](../../../SOURCE_PLAN.md)

[Очередь исследования](../../../keys.csv)

[Квитанции исходных файлов](../../../shared/receipts.csv)
"""
