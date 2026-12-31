"""Публичные агрегаты R130 без доходностей и ошибок отдельных выпусков"""

import csv
import json
from collections import Counter
from decimal import Decimal
from fractions import Fraction

from r130.results.sol_4.diagnostics import BP, CAPITAL, PRIORITY, ZERO

MASKED = "WITHHELD"


def _render(number, digits=2):
    if number is None or number == "UNKNOWN":
        return "UNKNOWN"
    if number == MASKED:
        return MASKED
    number = Fraction(number)
    return f"{Decimal(number.numerator) / Decimal(number.denominator):.{digits}f}"


def _text(number, digits=2):
    return _render(number, digits).replace(".", ",")


def _pct(number, digits=3):
    if number is None or number == "UNKNOWN":
        return "UNKNOWN"
    return _text(Fraction(number) * 100, digits) + "%"


def _mean(total, n):
    return Fraction(total) / n if n else None


def _write(output, name, rows):
    with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: value if value is not None else "UNKNOWN" for key, value in row.items()})


def _json_value(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def _eligible(row, criterion):
    if criterion == "exact":
        return row["status"] == "EXACT"
    return row["status"] in ("EXACT", "PARTIAL")


def _longest(rows, criterion):
    runs = []
    start = None
    for index, row in enumerate(rows):
        if _eligible(row, criterion):
            if start is None:
                start = index
        elif start is not None:
            runs.append((start, index))
            start = None
    if start is not None:
        runs.append((start, len(rows)))
    if not runs:
        return {"months": 0, "first_start": None, "first_end": None, "last_end": None}
    a, b = max(runs, key=lambda span: span[1] - span[0])
    return {
        "months": b - a, "first_start": rows[a]["start"],
        "first_end": rows[a]["end"], "last_end": rows[b - 1]["end"],
    }


def _continuity(rows, criterion):
    first = next((index for index, row in enumerate(rows) if _eligible(row, criterion)), None)
    nonqualifying = next((row["end"] for row in rows if not _eligible(row, criterion)), None)
    interruption = None if first is None else next(
        (row["end"] for row in rows[first:] if not _eligible(row, criterion)), None
    )
    per_year = Counter(row["end"][:4] for row in rows if _eligible(row, criterion))
    return {
        "eligible": sum(per_year.values()),
        "first_eligible_start": None if first is None else rows[first]["start"],
        "first_eligible_end": None if first is None else rows[first]["end"],
        "first_nonqualifying_end": nonqualifying,
        "first_interruption_after_eligible_end": interruption,
        "longest": _longest(rows, criterion),
        "years_12": [year for year, number in sorted(per_year.items()) if number == 12],
    }


def _widest(rows):
    defined = [row for row in rows if row["scenario_spread"] is not None]
    row = max(defined, key=lambda row: row["scenario_spread"], default=None)
    if row is None:
        return None
    spread = row["scenario_spread"]
    return {
        "start": row["start"], "end": row["end"],
        "weight": spread, "bp": spread * BP, "usd": spread * CAPITAL,
    }


def _counts(rows):
    states = Counter(row["status"] for row in rows)
    signs = {
        label: Counter(row[label] for row in rows) for label in ("flat_sign", "exit_loss_sign")
    }
    return {
        "months": len(rows),
        "exact": states["EXACT"], "partial": states["PARTIAL"],
        "cash_only": states["CASH_ONLY"], "unknown": states["UNKNOWN"],
        "scenario": states["EXACT"] + states["PARTIAL"],
        "strict_flip": sum(row["strict_flip"] is True for row in rows),
        "touch_zero": sum(row["touch_zero"] is True for row in rows),
        **{f"{label.lower()}_{sign.lower()}": counts[sign]
           for label, counts in signs.items() for sign in ("POSITIVE", "ZERO", "NEGATIVE", "UNKNOWN")},
    }


def _periods(study):
    modes, years = [], []
    groups = {}
    for row in study.months:
        groups.setdefault((row["mode"], row["variant"]), []).append(row)
    for (mode, variant), rows in groups.items():
        modes.append({
            "mode": mode, "variant": variant, **_counts(rows),
            "exact_continuity": _continuity(rows, "exact"),
            "scenario_continuity": _continuity(rows, "scenario"),
            "widest_spread": _widest(rows),
        })
        for year in sorted({row["end"][:4] for row in rows}):
            entries = [row for row in rows if row["end"].startswith(year)]
            counts = _counts(entries)
            widest = _widest(entries)
            years.append({
                "end_year": year, "mode": mode, "variant": variant, **counts,
                "year12_exact": counts["exact"] == 12,
                "year12_scenario": counts["scenario"] == 12,
                "widest_spread_bp": None if widest is None else widest["bp"],
            })
    return modes, years


def _technical(rows):
    result = []
    for mode in sorted({row["mode"] for row in rows}):
        matched = [r for r in rows if r["mode"] == mode and r["technical_known"] is not None]
        result.append({
            "mode": mode, "months": len(matched),
            "verified_rows": sum(r["verified_rows"] for r in matched),
            "technical_extra_rows": sum(r["technical_extra_rows"] for r in matched),
            "technical_exit_rows": sum(r["technical_exit_rows"] for r in matched),
            "months_with_extra": sum(r["technical_extra_rows"] > 0 for r in matched),
            "technical_complete_months": sum(r["technical_known"] == r["equity_weight"] > 0 for r in matched),
            "max_extra_weight": max((r["technical_extra_weight"] for r in matched), default=None),
            **{f"candidate_{series}": sum(r[f"candidate_{series}"] for r in matched) for series in PRIORITY},
        })
    return result


def _overlaps(comparisons):
    rows = []
    for (mode, (left, right)), count in comparisons.items():
        remainder = comparisons["CORE", (left, right)]["unequal"] - comparisons["V16", (left, right)]["unequal"]
        # Суммы парных разностей публикуются только для групп, где их разность не выделяет одну строку
        publishable = count["unequal"] != 1 and (mode == "CORE" or remainder != 1)
        mean = _mean(count["absolute_sum"] * BP, count["common"]) if publishable else MASKED
        rows.append({
            "mode": mode, "left": left, "right": right,
            **{key: count[key] for key in ("common", "equal", "unequal", "difference_ge_bp", "sign_different", "opposite")},
            "mean_absolute_difference_bp": _render(mean, 6),
        })
    return rows


def _median(totals):
    rows = []
    for mode, count in totals.items():
        n, months = count["compared"], count["months"]
        average_usd = (
            MASKED if count["changed_months"] == 1 else _mean(count["abs_delta"] * CAPITAL, months)
        )
        rows.append({
            "mode": mode, "months": months,
            "hidden": count["hidden"], "compared": n,
            "not_compared": count["hidden"] - n,
            "compared_snapshot": count["compared_snapshot"], "compared_s02": count["compared_s02"],
            "blind_coverage": _render(_mean(Fraction(n), count["hidden"]), 8),
            "median_mae_bp": _render(_mean(count["median_abs"] * BP, n), 6),
            "zero_mae_bp": _render(_mean(count["zero_abs"] * BP, n), 6),
            "median_bias_bp": _render(_mean(count["median_signed"] * BP, n), 6),
            "zero_bias_bp": _render(_mean(count["zero_signed"] * BP, n), 6),
            "median_weighted_abs_error_usd_per_month": _render(_mean(count["median_weighted_abs"] * CAPITAL, months), 6),
            "zero_weighted_abs_error_usd_per_month": _render(_mean(count["zero_weighted_abs"] * CAPITAL, months), 6),
            "mean_hidden_weight": _render(_mean(count["hidden_weight"], months), 10),
            "mean_compared_weight": _render(_mean(count["compared_weight"], months), 10),
            "mean_blind_changed_weight": _render(_mean(count["changed_weight"], months), 10),
            "survivor_missing": count["survivor_missing"],
            "mean_survivor_missing_weight": _render(_mean(count["survivor_missing_weight"], months), 10),
            "filled": count["fill_count"], "filled_months": count["filled_months"],
            "changed_months": count["changed_months"], "unavailable_fills": count["unavailable_fills"],
            "mean_filled_weight": _render(_mean(count["fill_weight"], months), 10),
            "mean_changed_weight": _render(_mean(count["fill_changed_weight"], months), 10),
            "fill_flat_sign_change": count["fill_flat_sign_change"],
            "fill_loss_sign_change": count["fill_loss_sign_change"],
            "mean_absolute_real_gap_shift_usd": _render(average_usd, 6),
        })
    return rows


def _continuity_text(group):
    parts = []
    for title, name in (("Точная оценка", "exact_continuity"), ("Сценарная оценка", "scenario_continuity")):
        row = group[name]
        longest = row["longest"]
        first = row["first_eligible_end"] or "UNKNOWN"
        gap = row["first_nonqualifying_end"] or "отсутствует"
        interruption = row["first_interruption_after_eligible_end"] or "отсутствует"
        parts.append(
            f"{title} - первое окончание {first}, первый пропуск {gap}, "
            f"первый разрыв после начала {interruption}, длиннейшая серия {longest['months']} "
            f"месяцев ({longest['first_end']} - {longest['last_end']})"
        )
    return f"- {group['mode']}, {group['variant']}. " + ". ".join(parts)


def _chapter(output, modes, technical, comparison, medians, ends):
    table = "\n".join(
        f"| {r['mode']} | {r['variant']} | {r['exact']} | {r['scenario']} | "
        f"{len(r['exact_continuity']['years_12'])} | {len(r['scenario_continuity']['years_12'])} | {r['strict_flip']} |"
        for r in modes
    )
    end_table = "\n".join(
        f"| {r['start']} - {r['end']} | {r['mode']} | {r['selected']} | "
        f"{_pct(r['known_weight'])} | {_pct(r['unknown_weight'])} | {r['status']} |"
        for r in ends if r["known_weight"] is not None
    )
    continuity = "\n".join(_continuity_text(row) for row in modes if row["variant"] == "SWITCH")
    by_mode = {row["mode"]: row for row in medians}
    by_tech = {row["mode"]: row for row in technical}
    core, v16 = by_mode["CORE"], by_mode["V16"]
    tech = by_tech["CORE"]
    snapshots = {
        row["mode"]: row for row in comparison if (row["left"], row["right"]) == ("snapshot", "s02")
    }
    peaks = {
        row["mode"]: row["widest_spread"] for row in modes if row["variant"] == "SWITCH"
    }
    widest_text = []
    for mode, widest in peaks.items():
        if widest is not None:
            widest_text.append(
                f"В {mode} наибольшая разность двух сценариев равна {_pct(widest['weight'])}, "
                f"или {_text(widest['bp'])} б.п. ({_text(widest['usd'])} USD на базу 100 000 USD), "
                f"на паре {widest['start']} - {widest['end']}."
            )
    widest_examples = " ".join(widest_text)
    median_table = "\n".join(
        f"| {r['mode']} | {r['compared']} из {r['hidden']} | "
        f"{_text(r['median_mae_bp'])} | {_text(r['zero_mae_bp'])} | "
        f"{_text(r['median_bias_bp'])} | {_text(r['zero_bias_bp'])} |"
        for r in medians
    )

    section = f"""# Что меняется при смене ряда и заполнении исходов

На 300 стартовых датах США сравниваются CORE и V16. Состав и равные доли фиксируются на сигнале. Каждой метке выделяется до 10% капитала, всему списку до 80%.
Основной ряд SWITCH берет snapshot целиком до окончания 29.10.2021, затем S02 целиком на двух оставшихся месяцах. Сравнение SNAPSHOT и S02 сохраняет те же доли и календарь

Точный месяц требует оценки всей положительной доли акций. Для частичной оценки считаем два сценария от исходного капитала.
В первом всем пропускам задан ноль. Во втором неизвестные выходы из индекса получают -100%, остальные пропуски ноль.
Разность равна неизвестному весу вышедших меток. Полная неизвестность положительной доли оставляет оба результата UNKNOWN

| Набор | Ряд | Точные из 300 | Со сценарием из 300 | 12 точных из 25 лет | 12 со сценарием из 25 лет | Строгая смена знака |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{table}

{continuity}

На двух последних парах чистый snapshot целиком UNKNOWN при положительной доле акций.
Для S02 по расписанию получены следующие веса

| Пара | Набор | Позиции | Известный вес | Неизвестный вес | Итог |
| --- | --- | ---: | ---: | ---: | --- |
{end_table}

{widest_examples}
Выход из состава сам по себе допускает разные причины, поэтому этот размах показывает действие условия сценария

На пересечении snapshot и S02 у CORE различны {snapshots['CORE']['unequal']} из {snapshots['CORE']['common']} чисел, у {snapshots['CORE']['opposite']} пар противоположные знаки.
Для V16 соответствующие числа {snapshots['V16']['unequal']} из {snapshots['V16']['common']} и {snapshots['V16']['opposite']}.
В порядке snapshot, S02, s03 для CORE есть {tech['technical_extra_rows']} технических кандидатов в {tech['months_with_extra']} месяцах, из них {tech['candidate_s02']} в S02 и {tech['candidate_s03']} в s03.
Технический потолок дает {tech['technical_complete_months']} полностью покрытых месяцев CORE.
Подтвержденных замен {tech['verified_rows']}. В проекции нет свидетельства общей базы поставщиков с учетом корпоративных действий. Для V16 технический прирост равен {by_tech['V16']['technical_extra_rows']}.
Техническая проверка измеряет наличие числа, а не сопоставимость цен или права держателя

## Слепая проверка медианы

У известных остающихся меток CORE скрываются строки с первым байтом SHA-256 от s|ticker|return меньше 51, затем нужна медиана как минимум десяти нескрытых доноров того же месяца.
Ноль оценивается на тех же скрытых строках, у которых рассчитана медиана. Ошибка со знаком равна оценке минус наблюдаемое изменение в данном архивном ряду.
Сопоставленные строки составляют в среднем {_pct(core['mean_compared_weight'])} капитала CORE и {_pct(v16['mean_compared_weight'])} капитала V16

| Набор | Сопоставлено | MAE медианы, б.п. | MAE нуля, б.п. | Смещение медианы, б.п. | Смещение нуля, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: |
{median_table}

Для реальных пропусков у остающихся меток использована медиана всех известных остающихся CORE с тем же порогом доноров. Для CORE она заполняет {core['filled']} из {core['survivor_missing']} пропусков у остающихся меток в {core['filled_months']} месяцах.
Средний вес, для которого результат меняется относительно нуля, равен {_pct(core['mean_changed_weight'], 4)} капитала, средний абсолютный сдвиг по всем 300 базам 100 000 USD равен {_text(core['mean_absolute_real_gap_shift_usd'])} USD.
На V16 меняется вклад одной позиции, средний вес {_pct(v16['mean_changed_weight'], 4)}. Точная величина такого сдвига остается вне публикации, поскольку раскрыла бы значение одного месяца.
Число месяцев CORE со сменой знака при подстановке медианы равно {core['fill_flat_sign_change']} для сценария нуля и {core['fill_loss_sign_change']} для сценария потери при выходе. Неизвестные исходы вышедших меток сохраняются отдельно

Скрытые строки представляют наблюдаемые остающиеся выпуски. Эта проверка измеряет ошибку на них. Качество подстановки для систематических пропусков и ушедших выпусков остается UNKNOWN.
Даты с 12 месячными оценками показывают календарное покрытие. Фактическая цена входа и результат непрерывного счета остаются UNKNOWN, торговый расчет сохраняет STOP
"""
    (output / "section.md").write_text(section, encoding="utf-8")


def publish(output, study, checks, prefix_end):
    modes, years = _periods(study)
    technical = _technical(study.measures)
    comparison = _overlaps(study.comparisons)
    medians = _median(study.median_totals)
    terminal = [row for row in study.months if row["end"] > "2021-10-29" and row["variant"] == "SWITCH"]
    public_months = [
        {key: value for key, value in row.items() if key not in ("flat_sign", "exit_loss_sign")}
        | {"scenario_spread_bp": None if row["scenario_spread"] is None else row["scenario_spread"] * BP}
        for row in study.months
    ]
    for name, rows in (
        ("months", public_months), ("years", years), ("sources", study.measures),
        ("cross_source", comparison), ("median_dates", study.median_dates), ("median", medians),
    ):
        _write(output, name, rows)
    summary = {
        "role": "sol_4", "scope": "US_DEVELOPMENT_ARCHIVE",
        "status": {
            "trading_and_account_path": "STOP", "comparable_basis_for_replacements": "UNKNOWN",
            "availability_at_entry": "UNKNOWN", "error_on_actual_missing_or_exiting": "UNKNOWN",
        },
        "calendar_pairs": len({row["end"] for row in study.months}),
        "comparisons_vs_r129": checks,
        "prefix_end_verified": prefix_end,
        "modes": modes, "technical": technical, "cross_source": comparison, "median": medians,
        "closing_pairs": [
            {key: value for key, value in row.items() if key not in ("flat_sign", "exit_loss_sign")}
            for row in terminal
        ],
    }
    (output / "summary.json").write_text(
        json.dumps(summary, default=_json_value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    _chapter(output, modes, technical, comparison, medians, terminal)
