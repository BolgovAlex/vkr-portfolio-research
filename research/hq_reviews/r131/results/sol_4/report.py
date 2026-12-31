"""Публичные счетчики и широкие денежные сводки R131"""

import csv
import json
from collections import Counter
from decimal import Decimal
from fractions import Fraction

from r131.results.sol_4.run import BP, CAPITAL, ZERO

PROTOCOL = "6071a6d057e8cd4dd258dcdc3e830320c9f29489"
ARTICLES = ("cash", "unpriced", "rounding", "whole")
MASKED = "WITHHELD"


def _text(number, digits=2):
    if number is None:
        return "UNKNOWN"
    if number == MASKED:
        return MASKED
    value = Fraction(number)
    decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return f"{decimal:.{digits}f}".replace(".", ",")


def _mean(values):
    return sum(values, ZERO) / len(values) if values else None


def _percent(number):
    if number is None or number == MASKED:
        return _text(number)
    return _text(number * 100, 4) + "%"


def _sum_fields(rows, keys):
    return {key: sum(row[key] for row in rows if row[key] is not None) for key in keys}


def _reference(root, before, n):
    path = root / "research/hq_reviews/r130/acceptance/CHAPTER.md"
    line = next(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("| J16 |") and "%" in line
    )
    cells = [cell.strip() for cell in line.strip("|").split("|")]
    expected = {
        label: Decimal(cells[index].replace("%", "").replace(",", "."))
        for index, label in enumerate(("unpriced", "rounding", "whole"), start=1)
    }
    matched = n == 137 and all(
        Decimal(_text(before[key] * 100, 3).replace(",", ".")) == value
        for key, value in expected.items()
    )
    return {
        "canonical": {key: str(value) for key, value in expected.items()},
        "canonical_months": 137, "comparison_months": n,
        "public_share_check": "MATCH_3_DECIMALS" if matched else "DIFFERENT_OR_PARTIAL",
    }


def _size_summary(root, study):
    sizes = study.sizes
    money = study.money
    observed = [row for row in sizes if row["priced"] is not None]
    counts = _sum_fields(
        observed, ("targets", "priced", "unpriced", "positive", "too_small",
                   "quantity_comparisons", "changed_quantities", "positive_to_zero")
    )
    changed_dates = sum(row["changed_quantities"] > 0 for row in observed)
    full = [row["rounding"] for row in money if row["full_pricing"]]
    before = {key: _mean([row[f"baseline_{key}"] for row in money]) for key in ARTICLES}
    after = {key: _mean([row[key] for row in money]) for key in (*ARTICLES, "buy_fee", "reserve")}
    delta = _mean([row["baseline_whole"] - row["whole"] for row in money])
    # Разность двух денежных сводок не должна выделять изменение одного назначения
    protected = changed_dates == 1
    published_before = before
    published_after = after
    if protected:
        published_before = {key: MASKED if key in ("whole", "rounding") else value for key, value in before.items()}
        published_after = {key: MASKED if key in ("whole", "rounding", "buy_fee", "reserve") else value
                           for key, value in after.items()}
    difference = MASKED if protected else delta
    return {
        "total_months": len(sizes), "valid_months": len(observed), "cash_only_months": sum(r["status"] == "CASH_ONLY" for r in observed),
        "status_counts": dict(Counter(r["status"] for r in sizes)),
        **counts,
        "changed_months": changed_dates,
        "lost_arithmetic_shares": sum(row["lost_arithmetic_shares"] for row in money),
        "fully_priced_positive_target_months": len(full),
        "mean_full_pricing_l1_gap_bp": _mean([value * BP for value in full]) if len(full) > 1 and not protected else None,
        "mean_shares_before_cost_rule": published_before, "mean_shares_E": published_after,
        "mean_purchase_notional_drop_share": difference,
        "mean_purchase_notional_drop_usd": difference * CAPITAL if difference not in (None, MASKED) else difference,
        "r130_reference": _reference(root, before, len(money)),
    }


def _holder_summary(study):
    old = study.old
    common = [row for row in old if row["common_session"] is not None]
    verified = [row for row in common if row["positive"] is not None]
    last = old[-1]
    groups = _sum_fields(
        verified,
        ("positive", "linked", "unlinked", "unclassified_next",
         "unchanged", "unchanged_linked", "unchanged_unlinked", "adjusted", "adjusted_linked",
         "path_unknown", "path_stop", "old_known_at_common", "old_unknown_at_common",
         "whole_old_package_known", "whole_targets_known"),
    )
    partial = [
        row for row in study.money if row["old_common_known_sum"] is not None and not row["old_common_complete"]
    ]
    completed = [row for row in study.money if row["old_common_complete"] is True]
    return {
        "month_slices": len(old), "common_session_months": len(common),
        "common_with_positive_months": sum(row["positive"] > 0 for row in verified),
        "common_unavailable_months": len(common) - len(verified),
        **groups,
        "incomplete_with_some_known_months": len(partial),
        "incomplete_known_position_marks": sum(row["old_marked"] for row in partial),
        "incomplete_with_no_known_months": sum(row["positive"] > 0 and not row["old_known_at_common"] for row in verified),
        "mean_known_old_value_on_partial_months_usd": (
            _mean([row["old_common_known_sum"] for row in partial]) if len(partial) > 1 else None
        ),
        "mean_value_on_full_old_package_months_usd": (
            _mean([row["old_common_known_sum"] for row in completed]) if len(completed) > 1 else None
        ),
        "cutoff": {key: last[key] for key in ("day", "end", "censored", "old_known_at_cutoff")},
        "transfer_reasons": dict(study.transfer_reasons),
    }


def _first(issues, stage):
    found = [(day, session, reason, count) for (point, day, session, reason), count in issues.items() if point == stage]
    if not found:
        return None
    day = min(row[0] for row in found)
    same_day = [(session, reason, count) for start, session, reason, count in found if start == day]
    recorded = [session for session, _, _ in same_day if session is not None]
    return {
        "signal": day, "first_located_session": min(recorded) if recorded else None,
        "positions": sum(row[2] for row in same_day),
        "reasons": [{"session": session, "reason": reason, "positions": count}
                    for session, reason, count in sorted(same_day, key=lambda row: (row[0] or "", row[1]))],
    }


def _csv(output, name, rows, fields=None):
    columns = tuple(rows[0]) if fields is None else fields
    with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "UNKNOWN" if value is None else value for key, value in row.items()})


def _json_value(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def _issue_text(kind, issue):
    if issue is None:
        return f"{kind} - разрыв не найден"
    session = issue["first_located_session"] or "UNKNOWN"
    reasons = ", ".join(sorted({row["reason"] for row in issue["reasons"]}))
    return f"{kind} - сигнал {issue['signal']}, первая локализованная сессия {session}, {reasons}"


def _chapter(output, s, h, first, entry_reasons):
    before, after = s["mean_shares_before_cost_rule"], s["mean_shares_E"]
    names = {
        "cash": "Исходные деньги", "unpriced": "Доля без условной цены",
        "rounding": "Остаток округления", "whole": "Стоимость целого количества",
        "buy_fee": "Комиссия по известным покупкам", "reserve": "Свободный остаток",
    }
    table = "\n".join(
        f"| {title} | {_percent(before[key]) if key in before else '-'} | {_percent(after[key])} |"
        for key, title in names.items()
    )
    entry_gap = _issue_text("Первый пробел при назначении", first["entry"])
    old_gap = _issue_text("Первый барьер старого пути", first["old"])
    controls = (
        "Средние доли J16 совпали с опубликованными числами R130 до трех десятичных знаков в процентах."
        if s["r130_reference"]["public_share_check"] == "MATCH_3_DECIMALS"
        else "Сверка с опубликованными средними J16 имеет статус DIFFERENT_OR_PARTIAL."
    )
    hold_reasons = h["transfer_reasons"]
    section = f"""# Что покупают условные равные доли при целых акциях

На 137 отдельных сигналах с июля 2010 по ноябрь 2021 года на каждый расчет выделяется 100 000 USD и ноль старых акций.
Заданные доли E фиксируются до чтения первой условной цены назначения. Количество равно целой части бюджета позиции, разделенного на цену.
При отсутствии цены ее бюджет остается обособленным.
Поправка E уменьшает допустимые цели перед округлением. В денежной разбивке 3 б.п. списываются один раз с известной стоимости целого количества.
Свободный остаток равен исходным деньгам плюс остаток округления минус комиссия

| Статья, доля начального капитала | Доли до комиссии R130 на том же списке | E |
| --- | ---: | ---: |
{table}

{controls}
Из {s['quantity_comparisons']} сопоставимых назначений количество меняется в {s['changed_quantities']} на {s['changed_months']} датах.
Среднее снижение номинала целых покупок равно {_text(s['mean_purchase_notional_drop_usd'])} USD на срез.
Пропущено {s['unpriced']} условных цен, из них {entry_reasons.get('NO_ENTRY', 0)} без назначения и {entry_reasons.get('QUOTE_UNKNOWN', 0)} с неизвестным статусом отметки.
У {s['fully_priced_positive_target_months']} срезов с положительной целью цены известны по всему списку.
На этих срезах средняя сумма модулей отклонений купленных долей от заданных составляет {_text(s['mean_full_pricing_l1_gap_bp'])} б.п. начального капитала

## Условия переноса старого держателя

Первую общую сессию можно наблюдать в {h['common_session_months']} из 137 срезов. На них {h['positive']} известных положительных количеств.
Перенос без смены единицы и при согласованных оценках подтвержден арифметически для {h['unchanged']} позиций. Из них {h['unchanged_linked']} имеют прямую связь со следующим выбранным набором и {h['unchanged_unlinked']} не имеют такой связи.
Подтвержденное преобразование с целым количеством найдено для {h['adjusted']} позиций. У {h['path_unknown']} стыков результат UNKNOWN. Среди них {hold_reasons.get('PRICE_CONFLICT', 0)} расхождений цены, {hold_reasons.get('PATH_BASIS_UNKNOWN', 0)} случаев с неподтвержденной единицей и {hold_reasons.get('NO_PATH', 0)} без встречной записи.
Число структурных остановок на общей сессии равно {h['path_stop']}.
Проверка следующего списка относится к старому держателю. Ее результат не задает покупку или продажу на общей сессии

{entry_gap}. {old_gap}

На общей сессии подтвержденная старая отметка дает оценку в исходной единице держателя. При известной старой позиции используем ее количество и старую отметку.
Для {h['old_known_at_common']} положительных позиций этот вклад в стоимость известен. Полностью оценен весь известный положительный пакет на {h['whole_old_package_known']} датах.
У {h['incomplete_with_some_known_months']} срезов известна часть старого пакета. Средняя сумма этой части составляет {_text(h['mean_known_old_value_on_partial_months_usd'])} USD.
На каждом таком срезе известная часть дает нижнюю границу при неотрицательных ценах остальных позиций. Полная сумма при пропусках остается UNKNOWN.
На 31.12.2021 у {h['cutoff']['censored']} положительных количеств следующая общая сессия за допуском. На закрытии старого периода есть {h['cutoff']['old_known_at_cutoff']} подтвержденных старых отметок

Денежные доли и штуки принадлежат разным расчетам. Срезы не образуют непрерывный счет, а условные назначения и старые отметки не подтверждают фактическое исполнение или получение денег. Для непрерывного счета с целыми акциями сохраняется STOP
"""
    (output / "section.md").write_text(section, encoding="utf-8")


def publish(root, output, study):
    size_summary = _size_summary(root, study)
    hold_summary = _holder_summary(study)
    first = {"entry": _first(study.first_issues, "ENTRY"), "old": _first(study.first_issues, "OLD_PATH")}
    summary = {
        "protocol_commit": PROTOCOL, "role": "sol_4", "scope": "US_DEVELOPMENT_ARCHIVE",
        "period": {"first_signal": study.sizes[0]["day"], "last_signal": study.sizes[-1]["day"], "last_end": study.sizes[-1]["end"]},
        "status": {
            "actual_execution_and_cash": "UNKNOWN", "old_value_if_marks_missing": "UNKNOWN",
            "whole_share_account_and_trading": "STOP",
        },
        "size": size_summary, "hold": hold_summary, "first_issues": first,
        "opening_reason_counts": dict(study.entry_reasons), "structural_checks": len(study.errors),
    }
    _csv(output, "size_dates", study.sizes)
    _csv(output, "holding_dates", study.old)
    _csv(output, "stops", study.errors, ("day", "stage", "reason"))
    (output / "summary.json").write_text(
        json.dumps(summary, default=_json_value, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _chapter(output, size_summary, hold_summary, first, study.entry_reasons)
