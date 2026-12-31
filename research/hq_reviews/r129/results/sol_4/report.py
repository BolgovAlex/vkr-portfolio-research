"""Итоговые агрегаты и фрагмент рукописи по фиксированным долям"""

import json
from collections import Counter
from decimal import Decimal
from fractions import Fraction


WITHHELD = "WITHHELD"
VALUE_FIELDS = ("known_contribution", "exact", "flat", "exit_loss", "flat_sign", "exit_loss_sign")


def public_month(row):
    """Сохранить вес и статус, скрыть число, раскрывающее единичный исход"""
    if row["publication"] == "AGGREGATE":
        return row
    return row | {name: WITHHELD for name in VALUE_FIELDS if row[name] is not None}


def _decimal(value, digits=2):
    if value is None:
        return "UNKNOWN"
    value = Fraction(value)
    decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return f"{decimal:,.{digits}f}".replace(",", " ").replace(".", ",")


def _pct(value):
    if value == WITHHELD:
        return WITHHELD
    return "UNKNOWN" if value is None else _decimal(value * 100, 3) + "%"


def _brief(row):
    fields = (
        "start", "end", "mode", "version", "selected", "equity_weight", "cash_weight",
        "result_status", "publication", "known_weight", "unknown_weight", "exit_unknown_weight",
        "known_positions", "unknown_positions", "exit_unknown_positions",
        "unknown_known_elsewhere", "exit_unknown_known_elsewhere", "unknown_all_versions",
        "known_contribution",
        "exact", "flat", "exit_loss", "scenario_spread", "scenario_spread_bp",
        "scenario_spread_usd", "max_single_unknown_weight", "max_single_exit_unknown_weight",
        "max_single_exit_unknown_bp", "scenario_switch",
    )
    exported = public_month(row)
    return {key: exported[key] for key in fields}


def _extreme(rows, key, *, defined=False):
    candidates = [
        row for row in rows
        if row[key] is not None and row[key] > 0
        and (not defined or row["flat"] is not None)
    ]
    return _brief(max(candidates, key=lambda row: row[key])) if candidates else None


def _groups(months):
    groups = {}
    for row in months:
        groups.setdefault((row["mode"], row["version"]), []).append(row)
    result = []
    for (mode, version), rows in groups.items():
        states = Counter(row["result_status"] for row in rows)
        switch = [row for row in rows if row["scenario_switch"] == "STRICT"]
        result.append({
            "mode": mode, "version": version, "months": len(rows),
            "complete_with_equity": states["EXACT"], "cash_only": states["CASH_ONLY"],
            "partial": states["PARTIAL"], "all_equity_unknown": states["UNKNOWN"],
            "strict_flip": len(switch),
            "touch_zero": sum(row["scenario_switch"] == "TOUCH" for row in rows),
            "first_strict_flip": _brief(switch[0]) if switch else None,
            "largest_scenario_spread": _extreme(rows, "scenario_spread"),
            "largest_exit_unknown": _extreme(rows, "exit_unknown_weight"),
            "largest_single_gap": _extreme(rows, "max_single_unknown_weight"),
        })
    return result


def _dump(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def _table_row(row):
    return (
        f"| {row['mode']} | {row['version']} | {row['complete_with_equity']} "
        f"| {row['cash_only']} | {row['partial']} | {row['all_equity_unknown']} "
        f"| {row['strict_flip']} | {row['touch_zero']} |"
    )


def _latest(rows):
    return "\n".join(
        f"| {row['start']} - {row['end']} | {row['mode']} | {_pct(row['known_weight'])} "
        f"| {_pct(row['unknown_weight'])} | {_pct(row['exit_unknown_weight'])} "
        f"| {_pct(row['flat'])} | {_pct(row['exit_loss'])} |"
        for row in map(public_month, rows) if row["version"] == "s02"
    )


def _peak_lesson(peak, largest_single, strongest_switch):
    lines = []
    if peak:
        lines.append(
            f"Среди определенных сценариев размах больше всего на "
            f"{peak['start']} - {peak['end']} у {peak['mode']} в {peak['version']}. "
            f"Неизвестный вес ушедших меток составил {_pct(peak['exit_unknown_weight'])} капитала "
            f"(точно {peak['exit_unknown_weight']}), что дает разницу "
            f"{_decimal(peak['scenario_spread_bp'])} б.п. или "
            f"{_decimal(peak['scenario_spread_usd'])} USD на условные 100 000 USD. "
            f"Сценарии дают {_pct(peak['flat'])} и {_pct(peak['exit_loss'])}"
        )
    if strongest_switch:
        lines.append(
            f"Наибольший размах при строгой смене знака - "
            f"{strongest_switch['start']} - {strongest_switch['end']} у "
            f"{strongest_switch['mode']} в {strongest_switch['version']}. "
            f"Условный результат с нулем для пропусков {_pct(strongest_switch['flat'])}, "
            f"с потерей веса ушедших меток {_pct(strongest_switch['exit_loss'])}"
        )
    if largest_single:
        weight = largest_single["max_single_exit_unknown_weight"]
        lines.append(
            f"В узком контроле на "
            f"{largest_single['start']} - {largest_single['end']} "
            f"одна пропущенная выбывшая позиция несет вес {_pct(weight)} "
            f"({largest_single['max_single_exit_unknown_bp']} б.п. или "
            f"{_decimal(weight * 100_000, 0)} USD при условном списании). "
            f"Это размер отдельного пробела в масштабе капитала"
        )
    return "\n\n".join(lines)


def write_report(output, months, coverage, years, checks, isolation):
    groups = _groups(months)
    early = [row for row in months if row["start"] == months[0]["start"]]
    latest_dates = {row["start"] for row in checks["outcomes"][-2:]}
    latest = [row for row in months if row["start"] in latest_dates]
    peak = _extreme(months, "scenario_spread")
    strongest_switch = _extreme(
        [row for row in months if row["scenario_switch"] == "STRICT"], "scenario_spread"
    )
    largest_single = _extreme(months, "max_single_exit_unknown_weight", defined=True)
    no_source_peak = max(coverage, key=lambda row: row["unknown_all_versions"])
    exit_no_source_peak = max(coverage, key=lambda row: row["exit_unknown_all_versions"])
    early_all = public_month(next(
        row for row in early if row["mode"] == "ALL" and row["version"] == "snapshot"
    ))
    max_dispute = max(coverage, key=lambda row: row["disputed_sign_weight"])
    fully_covered_by_any = Counter(
        row["mode"] for row in coverage if row["equity_weight"] > 0 and row["unknown_all_versions"] == 0
    )
    publication = Counter(row["publication"] for row in months)
    latest_core = next(
        row for row in coverage if row["start"] == months[-1]["start"] and row["mode"] == "CORE"
    )
    annual_flip = [
        {key: row[key] for key in ("end_year", "mode", "version", "strict_flip", "touch_zero")}
        for row in years if row["strict_flip"] or row["touch_zero"]
    ]
    summary = {
        "scope": "US_DEVELOPMENT_ARCHIVE",
        "role": "sol_4",
        "status": {
            "independent_market_result": "UNKNOWN",
            "availability_at_entry": "UNKNOWN",
            "nominal_entry_and_execution_price": "UNKNOWN",
            "account_path_and_trading": "STOP",
        },
        "period": {"first": months[0]["start"], "last": months[-1]["start"], "last_end": months[-1]["end"]},
        "published_count_checks": {
            "signals": len(checks["signals"]), "outcomes": len(checks["outcomes"]),
            "signal_keys": sum(row["members"] for row in checks["signals"]),
            "core_keys": sum(row["core"] for row in checks["signals"]),
            "full_keys": sum(row["full_id"] for row in checks["signals"]),
            "last_two_outcomes": checks["outcomes"][-2:],
        },
        "groups": groups,
        "max_defined_scenario_spread": peak,
        "max_defined_strict_flip": strongest_switch,
        "largest_single_exit_gap_where_scenarios_defined": largest_single,
        "largest_no_version_weight": no_source_peak,
        "largest_disputed_sign_weight": max_dispute,
        "fully_covered_by_any_with_equity": dict(fully_covered_by_any),
        "publication_counts": dict(publication),
        "largest_exit_no_version_weight": exit_no_source_peak,
        "yearly_sign_changes": annual_flip,
        "early_example": [_brief(row) for row in early],
        "last_two_pairs": [_brief(row) for row in latest],
        "latest_core_coverage": latest_core,
        "time_isolation": isolation,
    }
    (output / "summary.json").write_text(
        json.dumps(summary, default=_dump, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    group_table = "\n".join(_table_row(row) for row in groups)
    lessons = _peak_lesson(peak, largest_single, strongest_switch)
    elsewhere = ""
    if peak:
        elsewhere = (
            f"На паре наибольшего размаха {peak['start']} - {peak['end']} "
            f"{_pct(peak['exit_unknown_known_elsewhere'])} из {_pct(peak['exit_unknown_weight'])} "
            f"капитала с пропущенным исходом вышедших меток уже имеют оценку в другой версии. "
            f"Здесь предмет проверки - согласие поставок."
        )
    section = f"""# Насколько пропущенные исходы меняют месячную оценку

Для 300 интервалов между закрытиями с {months[0]['start']} по {months[-1]['end']} использованы два равных контроля. ALL берет весь состав на сигнале, CORE - строки с восемью признаками и кандидатом ключа. Для N подходящих меток вес одной позиции равен min(1/10, 4/(5N)). Остаток капитала остается в кассе с нулевым изменением. Вклад известных исходов равен сумме произведений исходных долей на месячные изменения. Доли вычислены до чтения будущих исходов и сохранены в исходной базе капитала

Отдельно для snapshot и S02 показаны полная оценка и два условных сценария. В первом неизвестные изменения приняты равными нулю. Во втором для неизвестных исходов вышедших из индекса меток принято изменение -100%, для остальных пропусков нулевое. Пока известна хотя бы часть положительной доли акций, разность сценариев равна весу неизвестных исходов вышедших меток. Когда ни одна положительная доля не получила оценки, оба результата UNKNOWN. Полностью денежный срез имеет точное нулевое изменение. Выход метки характеризует состав индекса, фактическое выбытие бумаги остается UNKNOWN

| Контроль | Версия | Полные месяцы с акциями | Только касса | Частичные | Весь вес акций UNKNOWN | Строгая смена знака | Касание нуля |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{group_table}

На первой паре {early_all['start']} - {early_all['end']} в ALL для snapshot известен вес {_pct(early_all['known_weight'])} капитала при {_pct(early_all['equity_weight'])} в акциях. Вклад известных исходов {_pct(early_all['known_contribution'])}, вес пропусков {_pct(early_all['unknown_weight'])}, из него {_pct(early_all['exit_unknown_weight'])} на вышедших метках. Сценарии дают {_pct(early_all['flat'])} и {_pct(early_all['exit_loss'])}. Для той же пары S02 оставил результат UNKNOWN

{lessons}

На двух новых парах S02 покрыл соответственно {checks['outcomes'][-2]['s02']} и {checks['outcomes'][-1]['s02']} из {checks['outcomes'][-1]['members']} исходных меток. Для snapshot обе пары остаются UNKNOWN при положительной доле акций

| Интервал | Контроль | Известный вес S02 | Неизвестный вес | Из него вышедшие метки | Ноль для пропусков | Потеря на выходах |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{_latest(latest)}

Для последнего CORE любая доступная версия покрывает {_pct(latest_core['any_weight'])} капитала. Вес положительных исходов по правилу согласия лежит между {_pct(latest_core['positive_lower'])} и {_pct(latest_core['positive_upper'])}. Нижняя оценка требует известного положительного знака и согласия всех известных версий. Верхняя добавляет весь спорный вес и вес без исхода. Знак не определяет величину изменения в деньгах


Объединение версий покрывает весь вес выбранных акций в {fully_covered_by_any['ALL']} месяцах ALL и {fully_covered_by_any['CORE']} месяцах CORE.
На паре {max_dispute['start']} - {max_dispute['end']} в {max_dispute['mode']} спорные знаки заняли {_pct(max_dispute['disputed_sign_weight'])} капитала, а положительный вес лежит в условном диапазоне {_pct(max_dispute['positive_lower'])} - {_pct(max_dispute['positive_upper'])}.
Полнота объединения описывает наличие сведений по ключам. Величины разных версий остаются раздельными

Для проверки пропусков один из приоритетов - {exit_no_source_peak['exit_unknown_all_versions_positions']} вышедших меток без исхода ни в одной версии на паре {exit_no_source_peak['start']} - {exit_no_source_peak['end']} в {exit_no_source_peak['mode']}.
Вес {_pct(exit_no_source_peak['exit_unknown_all_versions'])} означает {_decimal(exit_no_source_peak['exit_unknown_all_versions'] * 10_000)} б.п. или {_decimal(exit_no_source_peak['exit_unknown_all_versions'] * 100_000, 0)} USD в сценарии потери.
{elsewhere}
Самый большой вес без любой версии составил {_pct(no_source_peak['unknown_all_versions'])} на {no_source_peak['start']} - {no_source_peak['end']} в {no_source_peak['mode']}.
Для оставшихся в индексе меток оба сценария предполагают ноль, поэтому малый размах при большом весе пропусков оставляет их влияние неизвестным

В публикации {publication['SINGLE_OBSERVATION'] + publication['SINGLE_COMPLEMENT']} месячных строк сохраняют веса и статусы с пометкой WITHHELD для величин, из которых восстанавливался бы один исход.
Номинальная цена входа и фактическая доступность остаются UNKNOWN. Оценки относятся к отдельным месяцам разработки, проведение счета и торговля остаются STOP
"""
    (output / "section.md").write_text(section, encoding="utf-8")
