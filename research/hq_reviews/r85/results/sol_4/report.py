"""Сводки по ключам и фрагмент рукописи R85 Sol 4"""

from decimal import Decimal
from fractions import Fraction


SETS = {"cumulative": "Накопительный", "active": "Текущий", "upper": "Верхний по протоколу"}
GROUPS = ("KEEP", "NEW", "EXIT", "OLD")


def _metrics(rows):
    gaps = [row for row in rows if row["missing"]]
    return {"keys": len(rows), "date_security_pairs": len({(row["date"], row["security_id"]) for row in rows}),
            "dates": len({row["date"] for row in rows}), "gap_keys": len(gaps),
            "gap_date_security_pairs": len({(row["date"], row["security_id"]) for row in gaps}),
            "dates_with_gap": len({row["date"] for row in gaps})}


def _sets(rows):
    return {"cumulative": _metrics(rows), "active": _metrics([row for row in rows if row["group"] in ("KEEP", "NEW")]),
            "upper": _metrics([row for row in rows if row["price_possible"]])}


def describe_year(coverage, exits, followups):
    label = {key: sum(row["price_test"] == key for row in exits) for key in ("INSIDE", "OUTSIDE", "UNKNOWN")}
    inside = [row for row in exits if row["price_test"] == "INSIDE" and row["refusal_step_status"] == "DEFINED"]
    closest = min(inside, key=lambda row: (Fraction(row["first_refusal_bp"]), row["date"], row["security_id"]), default=None)
    followup_gaps = [row for row in followups if row["missing"]]
    return {"sets": _sets(coverage),
            "by_phase": {phase: _sets([row for row in coverage if row["phase"] == phase]) for phase in ("MARK", "CLOSE")},
            "by_group": {group: _metrics([row for row in coverage if row["group"] == group]) for group in GROUPS},
            "mandatory_active_marks": sum(row["mandatory_active_mark"] for row in coverage),
            "missing_mandatory_active_marks": sum(row["mandatory_active_mark"] and row["missing"] for row in coverage),
            "exit_price_tests": label, "smallest_positive_exit_refusal": closest,
            "exit_followup_keys": len(followups), "exit_followup_dates": len({row["date"] for row in followups}),
            "exit_followup_gaps": followup_gaps}


def describe_switch(coverage, date):
    close = {row["security_id"]: row for row in coverage if row["date"] == date and row["phase"] == "CLOSE"}
    mark = {row["security_id"]: row for row in coverage if row["date"] == date and row["phase"] == "MARK"}
    old_active = {code for code, row in close.items() if row["group"] in ("NEW", "KEEP")}
    new_active = {code for code, row in mark.items() if row["group"] in ("NEW", "KEEP")}
    common = sorted(close.keys() & mark.keys())
    examples = []
    for from_group in ("OLD", "EXIT"):
        code = next(code for code in common if close[code]["group"] == from_group and mark[code]["group"] == "NEW")
        examples.append({"security_id": code, "close": close[code], "mark": mark[code]})
    return {"date": date, "close_signal": next(iter(close.values()))["signal"], "mark_signal": date,
            "close_sets": _sets(list(close.values())), "mark_sets": _sets(list(mark.values())),
            "removed": sorted(old_active - new_active), "added": sorted(new_active - old_active), "examples": examples}


def number(exact, places):
    value = Fraction(exact)
    return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}".replace(".", ",")


def section(report):
    starts = report["starts"]
    rows = []
    for year, result in starts.items():
        for name, title in SETS.items():
            values = result["sets"][name]
            rows.append(f"| {year} | {title} | {values['keys']} | {values['gap_keys']} | "
                        f"{values['gap_date_security_pairs']} | {values['dates_with_gap']} |")
    table = "\n".join(rows)
    cut = report["switch_example"]
    old, waiting = cut["examples"]
    first19 = starts["2019"]["smallest_positive_exit_refusal"]
    first21 = starts["2021"]["smallest_positive_exit_refusal"]
    gap_items = []
    for item in starts.values():
        gap_items.extend(f"{row['date']} по {row['security_id']}" for row in item["exit_followup_gaps"])
    followups = ", ".join(gap_items)
    potential_gaps = sum(result["sets"]["upper"]["gap_keys"] for result in starts.values())
    excluded = report["gap_rows"] - potential_gaps
    no_active = sum(result["sets"]["active"]["gap_keys"] for result in starts.values())
    return f"""# Какие ценовые пропуски могут затронуть портфель

Пусть A - текущий состав, P - предыдущий состав, пустой на первом сигнале. При достижении `MARK` возможный входящий остаток ограничен P. Для решения обязательны отметки A, а цена вне A требуется при положительном остатке. На первом `CLOSE` до исполнения входящий остаток по-прежнему ограничен P, тогда как возможные заявки и требования к цене охватывают A ∪ P. Успешные покупки и отказ обязательной продажи оставляют возможные остатки в A ∪ P. Следующих заявок внутри окна нет, поэтому этот набор покрывает все закрытия вплоть до закрытия в день нового сигнала. Неисполненный обязательный выход блокирует новое решение. На достижимом `MARK` следующего окна верхняя граница входящих позиций снова равна предыдущему активному составу. Так индукция от пустого старта исключает `OLD` и допускает повторно включенную бумагу как `NEW`

| Год | Набор | Ценовые ключи с фазой | Пропуски с фазой | Пропуски по дате и выпуску | Даты с пропуском |
|---|---|---:|---:|---:|---:|
{table}

Проверены 24 сигнала и 504 закрытия, всего {report['coverage_rows']} записей. Из {report['gap_rows']} пропусков {excluded} можно исключить по структуре достигнутой фазы. Потенциально нужны {potential_gaps} пропусков, из них {no_active} видит фильтр текущего состава. Все 16 пропусков сигнальных отметок приходятся на `OLD`. Без наблюдения конкретных позиций и заявок оставшиеся ценовые даты показывают возможную зависимость

31.08.2021 у закрытия по сигналу {cut['close_signal']} накопительный список содержит {cut['close_sets']['cumulative']['keys']} ключа, из них {cut['close_sets']['upper']['keys']} потенциально нужны. У последующего `MARK` соответствующие размеры равны {cut['mark_sets']['cumulative']['keys']} и {cut['mark_sets']['upper']['keys']}. В активном списке сменилось {len(cut['added'])} из 16 выпусков. Для {old['security_id']} группа меняется с `OLD` на `NEW`, флаг потребности - с 0 на 1. У {waiting['security_id']} на старом закрытии возможен остаток `EXIT`. На достижимом новом сигнале это `NEW` с обязательной отметкой и нулевой возможностью входящего остатка. Такой порядок сохраняет проверку старой позиции до завершения дня

Для выбывшего выпуска с отметкой M и первым Close C нижний лимит продажи равен L = ceil(0,95 × M) в центах. Знаковый запас равен 10 000 × (C − L) / C б.п. При C ≥ L и L > 1 первый отказ наступает при снижении на C − L + 1 центов. Условные цены всех {report['exit_pairs']} пар внутри лимита, включая {starts['2019']['exit_price_tests']['INSIDE']} пар 2019 и {starts['2021']['exit_price_tests']['INSIDE']} пар 2021. Наименьший расчетный сдвиг до первого отказа в 2019 получается у {first19['security_id']} {first19['date']}. Отметка {first19['mark_cents']} центов дает лимит {first19['limit_cents']}, Close равен {first19['close_cents']}. Цена {first19['limit_cents']} проходит, {first19['first_refused_price_cents']} выходит за лимит. От исходного Close первый отказ составляет {first19['first_adverse_cents']} центов, или {number(first19['first_refusal_bp'], 4)} б.п. В 2021 минимум равен {number(first21['first_refusal_bp'], 4)} б.п. по {first21['security_id']} {first21['date']}

У {report['followup_rows']} ключей после первой сессии окна потребность зависит от подтверждения нулевого остатка на всех ветках, дошедших до даты. В трех из них цена отсутствует, хотя первое условное закрытие проходит лимит. Это {followups}. Достаточно доказанного отсутствия входящей позиции либо подтвержденной обязательной подачи и полного исполнения на каждой достижимой ветке. Факт выхода остается `UNKNOWN`. Ранее возникшие права и расчеты сохраняются по правилам протокола. Допуск к рыночному запуску `NOT_GRANTED`

[Протокол R85](../../../SCOPE.md)

[Сигнальные отметки R82](../../../../r82/shared/marks.csv)

[Закрытия 2019](../../../../r80/panel/closes_2019.csv)

[Закрытия 2021](../../../../r80/panel/closes_2021.csv)
"""
