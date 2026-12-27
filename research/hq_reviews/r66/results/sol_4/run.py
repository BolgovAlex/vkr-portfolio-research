"""Повтор диагностики дат и относительного стресса цены входа"""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BASE = "918ff1488794dd33da5899abb066a48a476706de"
CYCLE = "research/hq_reviews/r66"
FORECAST = "research/hq_reviews/r25/results/astra/forecasts.csv"
KIT_SHA256 = "141f8ee77cf5dfd08266e393fe6e3cb5661ca150ea8713ca8f04a5a942a38efc"


def pinned_inputs(repo):
    sources = []
    data = {}

    def fetch(path, digest):
        try:
            payload = (repo / path).read_bytes()
        except OSError as error:
            raise FileNotFoundError(path) from error
        if sha256(payload).hexdigest() != digest:
            raise ValueError(f"{path}/PINNED_HASH_MISMATCH")
        sources.append({"path": path, "sha256": digest})
        data[path] = payload

    def pins(path):
        return {key: sha for sha, key in (line.split(maxsplit=1) for line in data[path].decode().splitlines())}

    root_kit = f"{CYCLE}/kit.sha256"
    fetch(root_kit, KIT_SHA256)
    current = pins(root_kit)
    for name in ("panel.csv", "events.csv", "gaps.csv"):
        key = f"{CYCLE}/observations/{name}"
        fetch(key, current[key])
    for number in range(65, 58, -1):
        path = f"research/hq_reviews/r{number}/kit.sha256"
        fetch(path, current[path])
        current = pins(path)
    manifest = "research/hq_reviews/r58/inputs/manifest.csv"
    fetch(manifest, current[manifest])
    digest, = (row["sha256"] for row in csv.DictReader(data[manifest].decode().splitlines()) if row["path"] == FORECAST)
    fetch(FORECAST, digest)
    return sources


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if rows:
        fields = list(dict.fromkeys(field for row in rows for field in row))
        with path.open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def display(value, places=2):
    ratio = Fraction(value)
    decimal = Decimal(ratio.numerator) / Decimal(ratio.denominator)
    return f"{decimal:,.{places}f}".replace(",", " ").replace(".", ",")


def manuscript(result):
    summary = result["summary"]
    timing = summary["timing"]["overall"]
    losses = summary["price_losses"]
    comparable = losses["overall"]
    gross = summary["entry_stress"]
    average = gross["equal_date_mean"]
    worst = max((row for row in result["rows"] if row["status"] == "CONDITIONAL"),
                key=lambda row: abs(Fraction(row["aligned_minus_calendar_bp"])))
    example, = (row for row in result["tables"]["entry_stress_price_example.csv"] if row["signal"] == "2020-01-31")
    example_date = gross["by_signal"][example["signal"]]
    calendar_flips = [row for row in result["tables"]["price_loss_by_date.csv"] if row["strict_flip"]]
    stress_flips = [row for row in gross["by_signal"].values() if row["strict_status"] == "CROSS"]
    price_flip_lines = "\n".join(
        f'| {row["signal"]} | {display(row["aligned_loss_bp"], 3)} | {display(row["calendar_loss_bp"], 3)} |'
        for row in calendar_flips
    )
    stress_flip_lines = "\n".join(
        f'| {row["signal"]} | {display(row["first_zero_shock_bp"], 6)} | '
        f'{display(row["delta_0_bp"], 3)} | {display(row["delta_100_bp"], 3)} |'
        for row in stress_flips
    )
    tail = [display(comparable[f"calendar_minus_aligned_d{level}_bp"]) for level in ("05", "50", "95")]
    return f"""## Как датировка доходности меняет сравнение прогнозов

На рынке США сопоставлены прогнозы исторической модели H и бустинга B до выбора портфеля. Ценовая диагностика использует {summary['coverage']['price_pairs']} завершенных пар из 11 сигналов. Согласованный интервал идет от первого закрытия после сигнала до первого закрытия следующего окна. Календарная альтернатива начинается на закрытии сигнала и заканчивается последним закрытием месяца. В обеих ценовых сериях права исключены

Пусть M и E - цены сигнала и назначенного входа, T и U - последнее закрытие месяца и назначенный выход. При переходе от T/M - 1 к U/E - 1 вклад входа равен (T + U)(1/E - 1/M)/2, вклад выхода - (U - T)(1/E + 1/M)/2. Это средние при двух порядках подстановки. Замена входа меняет знаменатель каждого отношения, тогда как замена выхода держит его фиксированным на соответствующем шаге. Вклады в среднем составили {display(timing['mean_entry_bp'])} и {display(timing['mean_exit_bp'])} б.п. доходности. Итоговый сдвиг {display(timing['mean_total_shift_bp'])} б.п. заметно меньше среднего абсолютного сдвига {display(timing['mean_abs_shift_bp'])} б.п.

Наибольшее расхождение у {worst['security_id']} на сигнале {worst['signal']}. Назначенный вход стоит {display(worst['entry_usd'])} USD против {display(worst['signal_usd'])} USD в день сигнала, назначенный выход - {display(worst['exit_usd'])} USD против {display(worst['end_usd'])} USD в конце месяца. Вклады входа и выхода составляют {display(worst['entry_bp'])} и {display(worst['exit_bp'])} б.п., общий сдвиг {display(worst['aligned_minus_calendar_bp'])} б.п.

На тех же парах разность B-H по средней потере трех квантилей составляет {display(comparable['aligned_loss_bp'], 3)} б.п. в согласованном окне и {display(comparable['calendar_loss_bp'], 3)} б.п. в календарном. Отрицательная разность соответствует меньшей потере B. Разности сдвигов по квантилям 5%, 50% и 95% равны {tail[0]}, {tail[1]} и {tail[2]} б.п. перед делением на три. Эффект верхнего хвоста больше по модулю и направлен в сторону B, нижний хвост действует в обратную сторону. Знак меняется у {comparable['key_strict_flips']} отдельных пар и у {losses['issuer_strict_flips']} выпусков по среднему на имеющихся датах. По месяцам меняются три знака

| Сигнал | B-H, согласованные даты, б.п. | B-H, календарные даты, б.п. |
| --- | ---: | ---: |
{price_flip_lines}

[Рисунок по 11 сигналам](figure.svg)

## Чувствительность к цене входа с учетом прав

Для валовой доходности доступны {gross['n_known']} из {gross['n_calendar']} завершенных ключей. Два UNKNOWN сохраняют пропуски внутренней цены и условий права. Последние 16 ключей остаются без следующего закрытия. При общем повышении только входа на долю s считаем Y(s) = (U + D) / (E(1 + s)) - 1, где D - права после входа и до выхода включительно. В координате u = 1/(1+s) потери обеих моделей кусочно-линейны. Все узлы находятся из равенств между Y и одним из шести исходных квантилей на выпуск. Между соседними узлами корень находится прямой линейной формулой, а смену знака подтверждают знаки по обе стороны. Среднее строится по известным выпускам внутри даты и затем поровну по 11 датам

| Сигнал | Порог равенства, б.п. ухудшения входа | B-H при 0 б.п., б.п. потери | B-H при 100 б.п., б.п. потери |
| --- | ---: | ---: | ---: |
{stress_flip_lines}

Каждый из этих порогов сопровождается строгой сменой знака при выходе за границу. Например, на сигнале {example['signal']} порог {display(example['boundary_shock_bp'], 6)} б.п. соответствует {display(Fraction(example['boundary_shock_bp']) / 100, 6)}%. Для {example['security_id']} исходный вход {display(example['entry_usd'])} USD на этом пороге становится {display(example['entry_at_boundary_usd'], 6)} USD. При проверенном сдвиге {display(example['witness_shock_bp'], 6)} б.п. разность по дате уже {display(example_date['strict_witness_delta_bp'], 6)} б.п. На равном среднем дат ни касания нуля, ни смены знака в интервале от 0 до 1% нет. На всех {average['interior_knots']} внутренних узлах и концах средняя разность лежит от {display(average['min_delta_bp'], 6)} до {display(average['max_delta_bp'], 6)} б.п. У сигнала 31.08 внутренний максимум выше обеих конечных оценок, а у 30.09 внутренний минимум ниже обеих, поэтому одних концов диапазона недостаточно. Потери измерены в шкале доходности, а шок - в процентах исходной цены входа

Выбор датировки меняет выводы по отдельным датам и бумагам, а агрегированный знак устойчив в пределах этих двух диагностик. Малое число дат, пересекающиеся обучающие интервалы и условность исходов ограничивают вывод данными разработки. Исполнение, доступный объем и глубина аукциона остаются неизвестными
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    operational = {
        "base_sha": BASE, "annual_attempts": "CLOSED", "new_market_run": "NOT_GRANTED",
        "strict_transition_2020_03_02": "STOP",
        "forecast_release_at_utc": "UNKNOWN", "real_execution": "UNKNOWN", "order_book_depth": "UNKNOWN",
    }
    try:
        sources = pinned_inputs(repo)
    except (FileNotFoundError, KeyError, ValueError) as error:
        status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
        write_json(out / "status.json", {**operational, "status": status, "issues": [{"key": "pins", "reason": str(error)}]})
        return 2

    from adapter import analyze
    from loss_compare import timing_svg

    result = analyze(repo / CYCLE / "observations", repo / FORECAST, None)
    write_json(out / "status.json", {**operational, **{key: value for key, value in result.items() if key not in {"rows", "tables"}}})
    for name, rows in {**result["tables"], "input_versions.csv": sources, "timing.csv": result["rows"]}.items():
        write_csv(out / name, rows)
    if result["status"] != "OK":
        return 2
    (out / "section.md").write_text(manuscript(result), encoding="utf-8")
    (out / "figure.svg").write_text(timing_svg({"summary": result["summary"]["price_losses"], "rows": result["tables"]}), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
