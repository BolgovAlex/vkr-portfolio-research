"""Публичные результаты месячного сравнения R138"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r138.results.sol_2 import report, study


REV = "244ba3a83c19811927866882d5c24900c715de32"
TASK = Path("research/hq_reviews/r138")
TABLES = ("pairs", "intervals", "tails", "late")


def fmt(value, places=3):
    if value is None:
        return "UNKNOWN"
    if value != 0 and round(value, places) == 0:
        return f"{value:.8f}".rstrip("0").replace(".", ",")
    return f"{value:.{places}f}".replace(".", ",")


def metric(row, field="mean_bps"):
    return fmt(row[field]) if row[field] is not None else row["status"]


def ci(row):
    if row["lower_bps"] is None:
        return row["status"]
    return f'от {fmt(row["lower_bps"])} до {fmt(row["upper_bps"])}'


def section(data):
    values = {(r["contrast"], r["target"], r["metric"]): r for r in data["pairs"]}
    intervals = {(r["contrast"], r["target"], r["metric"], r["block_months"]): r for r in data["intervals"]}
    late = next(r for r in data["late"] if (r["contrast"], r["target"], r["metric"]) == report.PRIMARY)
    gates = data["decision"]
    labels = dict(PASS="условие выполнено", NOT_ESTABLISHED="эквивалентность не установлена",
                  LEFT_SUPERIOR="положительный критерий выполнен", RIGHT_SUPERIOR="выполнен обратный критерий",
                  UNDETERMINED="превосходство не установлено", REJECT="условие не прошло", UNKNOWN="UNKNOWN")
    headline = values[report.PRIMARY]
    reference = data["preserved_effect"]
    preserved = fmt(reference["percent"]) + "%" if reference["percent"] is not None else reference["status"]
    blocks = [f"| {b} | {ci(intervals[*report.PRIMARY, b])} |" for b in report.BLOCKS]
    sign_note = ""
    if gates["equivalence"] == "PASS" and all(
        (upper := intervals[*report.PRIMARY, b]["upper_bps"]) is not None and upper < 0 for b in report.BLOCKS
    ):
        sign_note = ". Все три интервала лежат ниже нуля. Величина различия укладывается в полосу эквивалентности"
    controls = []
    for name in study.TARGETS:
        first = values["simple/retain", name, "growth"]
        second = values["simple/radial", name, "growth"]
        a = values["simple/retain", name, "investment"]
        b = values["simple/retain", name, "turnover"]
        controls.append(f'| {name} | {metric(first)} | {metric(second)} | {metric(a)} | {metric(b)} | '
                        f'{first["pairs"]} / {second["pairs"]} |')
    drivers = []
    for lhs, rhs in study.METHOD_PAIRS:
        p = f"{lhs}/{rhs}"
        fields = ("commission_saved", "shift_saved", "price", "multiplier")
        cells = " | ".join(metric(values[p, "robust", field]) for field in fields)
        drivers.append(f'| {lhs} минус {rhs} | {cells} | {values[p, "robust", "price"]["pairs"]} |')
    tail = [
        f'| {r["method"]} | {metric(r, "mean_tail_loss_bps")} | {r["contributors"]} | '
        f'{r["nonzero_contributors"]} | {r["losing_contributors"]} | {fmt(r["tail_mass_months"], 1)} |'
        for r in data["tails"]
    ]
    sources = []
    for key in report.MODELS:
        turn = values["robust/control", key[1], "turnover"]
        r = values[key]
        sources.append(f'| {key[1]} | {metric(r)} | {ci(intervals[*key, 6])} | {metric(turn)} | {r["pairs"]} |')
    stop = f'Расчет остановлен с кодом {data["stop"]}\n\n' if data["stop"] else ""
    return f"""# Практическая эквивалентность простого ограничения покупок

{stop}На {data["scope"]["strict_signals"]} строгих переходах США simple и retain сравниваются из одного входящего состояния H при задержке всей выручки. У главной цели robust разность месячного лог-роста simple минус retain равна {metric(headline)} б.п. на {headline["pairs"]} общих переходах. В выборку входят {data["strict"]["common_refusals"]} дат общего отказа. Модельная допустимость проверена для {data["strict"]["validated_packages"]} пакетов, численная граница упущенного вложения для {data["strict"]["validated_exposure_bounds"]} целей

Для эквивалентности весь 95%-й интервал с блоком 6 месяцев должен быть строго внутри ±{fmt(data["threshold_bps"])} б.п. Результат - {labels[gates["equivalence"]]}. Критерий направленного превосходства отдельно требует среднего эффекта величиной не меньше порога и границы интервала по одну сторону нуля. Для главной пары {labels[gates["growth_superiority"]]}{sign_note}

| Блок, мес. | 95%-й парный интервал лог-роста, б.п. |
| ---: | ---: |
{chr(10).join(blocks)}

Общий знаменатель интервала строится из календарных месяцев, в каждом из 10 000 круговых повторов среднее рассчитано по пригодным парам. Блоки 3 и 12 месяцев проверяют чувствительность

## Какую часть преимущества сохраняет simple

Рост simple и retain относительно radial составил соответственно {metric(values[report.SIMPLE])} и {metric(values[report.BASELINE])} б.п. на месяц. Отношение этих двух средних равно {preserved} на {reference["pairs"]} переходах. По simple против radial {labels[gates["simple_vs_radial"]]}, по retain против radial {labels[gates["retain_vs_radial"]]}. Доля описывает сохраненный эффект внутри этого разового опыта. Значение выше 100% допустимо

| Исходная цель | simple минус retain, лог-рост | simple минус radial, лог-рост | simple минус retain, F | simple минус retain, оборот | Пар роста |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(controls)}

В таблицах разности выражены в б.п. Лог-рост - натуральный логарифм отношения месячных множителей, F и оборот отнесены к входящему капиталу. При подсчете множителя капитал после сделки A уже включает комиссию и смещение цены. Положительные значения в двух столбцах экономии означают меньшие расходы слева. Ценовой вклад показывает переоценку разности конечных долей

| Сравнение robust | Экономия комиссии | Экономия сдвига | Цена | Простой множитель | Пар цены |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(drivers)}

## Нижний хвост и вклад прогноза

В нижнем хвосте множителей берется средняя потеря 1 минус множитель на ровно 5% общих месяцев. Граничный месяц учитывается пропорционально недостающей массе

| Метод robust | Средняя потеря, б.п. | Месячных вкладов | Ненулевых | Положительных потерь | Масса в месяцах |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(tail)}

| Цель контроля с методом simple | Лог-рост robust минус контроль, б.п. | 95% ДИ, 6 мес. | Оборот, б.п. | Пар |
| --- | ---: | ---: | ---: | ---: |
{chr(10).join(sources)}

Вклад бустинга требует положительного критерия одновременно против history и half. Против history {labels[gates["ml_vs_history"]]}, против half {labels[gates["ml_vs_half"]]}. Совместно {labels[gates["ml"]]}

В позднем окне для главной пары известно {late["pairs"]} исходов, еще {late["unknown"]} несравнимы. WITHHELD обозначает защищенное среднее, из которого мог бы выделяться малый вклад. Эквивалентность относится к среднему месячному лог-росту на данных разработки. Риск годовой политики и независимое подтверждение UNKNOWN, фактическое исполнение STOP
"""


def write_report(output, data):
    output.mkdir(parents=True, exist_ok=False)
    for name in TABLES:
        rows = data[name]
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({k: "UNKNOWN" if v is None else v for k, v in row.items()} for row in rows)
    (output / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    (output / "section.md").write_text(section(data), encoding="utf-8")


def main(repo, output, root):
    rows, issue = study.read(root)
    data = report.build(rows, issue)
    data["base"] = REV
    data["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    write_report(output, data)
    print(data["status"], f'{data["scope"]["signals"]}/{sum(study.COUNTS.values())}')


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R138_DATA")
    main(*map(Path, sys.argv[1:]))
