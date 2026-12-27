"""Повтор условного парного сравнения по датам разработки США"""

import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import analyze
from summary import aggregate


BASE = "918ff1488794dd33da5899abb066a48a476706de"
OBSERVATIONS = "research/hq_reviews/r66/observations"
FORECASTS = "research/hq_reviews/r25/results/astra/forecasts.csv"
MATRICES = "research/hq_reviews/r25/results/astra/matrices"
MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")


def verify_inputs(root):
    versions = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative} - другой SHA-256")
        versions[relative] = actual
    return versions


def exact(value):
    if isinstance(value, F):
        return str(value)
    if value is None:
        return "UNKNOWN"
    if isinstance(value, dict):
        return {key: exact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [exact(item) for item in value]
    return value


def dump_table(path, rows):
    if rows:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(exact(rows))


def dump_json(path, value):
    path.write_text(json.dumps(exact(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def display(value, *, places=2, signed=False):
    ratio = F(value)
    with localcontext() as context:
        context.prec = 70
        number = D(ratio.numerator) / D(ratio.denominator)
        sign = "+" if signed and ratio else ""
        return format(number, f"{sign},.{places}f").replace(",", "\u00a0").replace(".", ",")


def label(entry):
    return MONTHS[int(entry[5:7]) - 1]


def tail_explanation(rows, average, level, bucket):
    month = [row for row in rows if row["signal"] == average["signal"] and row["status"] == "CONDITIONAL"]
    beyond_both = [row for row in month if row["h_bucket"] == row["b_bucket"] == bucket]
    contribution = sum((F(row[f"d{level}_bp"]) for row in beyond_both), F(0)) / average["observed"]
    return len(beyond_both), contribution


def section(report, tables):
    if report["status"] != "OK":
        return "# Сопоставление квантилей прогнозов\n\nРасчет остановлен на проверке целостности. Ключ и причина сохранены в квитанции\n"
    summary = tables["summary"]
    primary = summary["primary"]
    contribution = summary["quantile_contributions"]
    coverage = {row["model"]: row for row in tables["coverage"] if row["signal"] == "ALL_DATES"}
    h, b = coverage["H"], coverage["B"]
    influence = {row["omitted_signal"]: row for row in tables["leave_one"]}
    monthly = [row for row in tables["months"] if row["observed"]]
    by_influence = sorted(monthly, key=lambda row: -abs(influence[row["signal"]]["change_from_baseline_bp"]))
    dominant, second = by_influence[:2]
    selected = []
    for row in monthly:
        values = [display(row[field], signed=True) for field in ("d05_bp", "d50_bp", "d95_bp", "delta_bp", "contribution_bp")]
        values.append(display(influence[row["signal"]]["remaining_delta_bp"], signed=True))
        selected.append("| " + " | ".join([label(row["entry"]), str(row["observed"]), *values]) + " |")
    reversals = ", ".join(label(row["entry"]) for row in monthly if row["median_relation"] == "OPPOSITE")
    wider = next(row for row in tables["width_groups"] if row["width_relation"] == "B_WIDER")
    narrower = next(row for row in tables["width_groups"] if row["width_relation"] == "B_NARROWER")
    repeats = tables["forecast_repeats"][0]
    bounds = summary["all_calendar_pairs_bound_bp"]
    upper_count, upper_part = tail_explanation(report["rows"], dominant, "95", "ABOVE")
    lower_count, lower_part = tail_explanation(report["rows"], second, "05", "BELOW")
    return f"""# Что показывают прогнозные квантили на одних и тех же акциях

Исторический прогноз H и бустинг B сопоставлены на {summary["observed"]} из {summary["calendar_pairs"]} пар выпуска и даты на данных США. Для каждого сигнала условная доходность рассчитана между первыми закрытиями двух соседних окон. В нее входит изменение цены и начисленные после входа права, включая дату выхода. {summary["unknown"]} исхода остаются неизвестными, еще {summary["incomplete"]} относятся к незавершенному декабрьскому окну

Квантильная потеря измерена в базисных пунктах шкалы простой доходности. Сначала усреднены три уровня и доступные выпуски на каждой дате, затем {summary["observed_dates"]} дат с одинаковым весом. Средняя потеря H составила {display(primary["h_bp"])} б.п., B - {display(primary["b_bp"])} б.п., разность B минус H равна {display(primary["delta_bp"], signed=True)} б.п. В эту разность уровни 5%, 50% и 95% внесли соответственно {display(contribution["d05_bp"], signed=True)}, {display(contribution["d50_bp"], signed=True)} и {display(contribution["d95_bp"], signed=True)} б.п. Положительный вклад нижнего квантиля означает более высокую потерю B на этом уровне. Знак медианной разности расходится со знаком трехуровневой оценки в следующих окнах по месяцу входа - {reversals}

| Месяц входа | Доступно | 5%, б.п. | 50%, б.п. | 95%, б.п. | Среднее, б.п. | Вклад даты в общий итог, б.п. | Итог без даты, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(selected)}

Наибольшее влияние имеют {label(dominant["entry"])} и {label(second["entry"])}. В апрельском окне разность по верхнему квантилю равна {display(dominant["d95_bp"], signed=True)} б.п. На исходы выше обеих верхних границ пришлось {display(upper_part, signed=True)} б.п. этой средней разности по всему окну. Число таких исходов равно {upper_count}. Выше обеих границ разность потерь постоянна по исходу и определяется расстоянием между прогнозными квантилями. При исключении апрельского окна итог меняет знак и равен {display(influence[dominant["signal"]]["remaining_delta_bp"], signed=True)} б.п. В мартовском окне разность по нижнему квантилю равна {display(second["d05_bp"], signed=True)} б.п. Из нее {display(lower_part, signed=True)} б.п. дали {lower_count} исходов ниже обеих нижних границ. При исключении мартовского окна итог равен {display(influence[second["signal"]]["remaining_delta_bp"], signed=True)} б.п.

| Центральный интервал 90% | Ширина, б.п. | Попадания, % | Ниже, % | Выше, % | Ровно на границе, % | Попадания при общей меньшей ширине, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| H | {display(h["width_bp"])} | {display(h["hit_pct"])} | {display(h["below_pct"])} | {display(h["above_pct"])} | {display(h["boundary_pct"])} | {display(h["common_width_hit_pct"])} |
| B | {display(b["width_bp"])} | {display(b["hit_pct"])} | {display(b["below_pct"])} | {display(b["above_pct"])} | {display(b["boundary_pct"])} | {display(b["common_width_hit_pct"])} |

Оба прогноза покрыли по {h["hit_count"]} исходов, а интервал B в среднем уже на {display(h["width_bp"] - b["width_bp"])} б.п. Все {wider["b_only"]} попаданий только B пришлись на пары с более широким интервалом B, все {narrower["h_only"]} попаданий только H - на пары с более широким интервалом H. При симметричном сужении обоих интервалов до меньшей парной ширины доля попаданий B выше на {display(b["common_width_hit_pct"] - h["common_width_hit_pct"])} п.п. Это сравнение при фиксированной ширине и прежних центрах. Доли попаданий взвешены поровну по датам. Например, на первой дате {repeats["issued_pairs"]} выпускам H соответствовала одна и та же тройка квантилей

На девяти датах с полным набором из 16 исходов разность трехуровневой потери остается отрицательной, {display(summary["complete_only"]["delta_bp"], signed=True)} б.п. Разность по медиане меняется с {display(primary["d50_bp"], signed=True)} до {display(summary["complete_only"]["d50_bp"], signed=True)} б.п. Равный вес для каждого из известных выпусков дает {display(summary["observed_equal_pair_weight"]["delta_bp"], signed=True)} б.п. При фиксированном весе 1/{summary["calendar_pairs"]} для всех завершенных ключей и допущении Y ≥ -1 точная консервативная граница разности составляет от {display(bounds["lower"], signed=True)} до {display(bounds["upper"], signed=True)} б.п. Экстремумы для каждого из двух неизвестных исходов рассчитаны на общем Y для обоих прогнозов в узлах их квантилей и на нижней границе

Результат характеризует условную проверку на 11 интервалах разработки. Обучающие выборки перекрываются, некоторые прогнозы повторяются между бумагами, время публикации архивных прогнозов неизвестно. Исключения по одной дате измеряют влияние месяца, а сравнение дат с полностью известными исходами показывает чувствительность к пропускам
"""


def main(root, output):
    versions = verify_inputs(root)
    report = analyze(root / OBSERVATIONS, root / FORECASTS, root / MATRICES)
    output.mkdir(parents=True, exist_ok=False)
    tables = {}
    if report["status"] == "OK":
        dump_table(output / "losses.csv", report["rows"])
        tables = aggregate(report["rows"])
        for name in ("months", "leave_one", "coverage", "width_groups", "forecast_repeats", "missing_bounds"):
            dump_table(output / f"{name}.csv", tables[name])
        dump_json(output / "summary.json", tables["summary"])
    dump_json(output / "receipt.json", dict(
        base_revision=BASE, input_sha256=versions, status=report["status"], issues=report["issues"],
        scope="US_DEVELOPMENT_CONDITIONAL", release_at_utc="UNKNOWN",
        whole_account={"status": "STOP", "last_common": "2020-04-30", "new_admission": "NOT_GRANTED"},
    ))
    (output / "section.md").write_text(section(report, tables), encoding="utf-8")


if __name__ == "__main__":
    root_arg, output_arg = map(Path, sys.argv[1:])
    main(root_arg, output_arg)
