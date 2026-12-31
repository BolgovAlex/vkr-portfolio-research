"""Выходы Sol 2 для разовой пробы R137"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r137 import feed
from r137.results.sol_2 import report, study


REV = "e7011e738fddfb1b7dc1547a632ff8add86197e9"
TASK = Path("research/hq_reviews/r137")
TABLES = ("pairs", "decomposition", "risk", "intervals", "late")


def fmt(value, digits=3):
    if value is None:
        return "UNKNOWN"
    if value and round(value, digits) == 0:
        return f"{value:.8f}".rstrip("0").replace(".", ",")
    return f"{value:.{digits}f}".replace(".", ",")


def show(row, metric="mean_bps", divisor=1, digits=3):
    value = row[metric]
    return fmt(value / divisor, digits) if value is not None else row.get("status", row.get("tail_status", "UNKNOWN"))


def ci(row, divisor=1):
    return (f'от {fmt(row["lower_bps"] / divisor)} до {fmt(row["upper_bps"] / divisor)}'
            if row["lower_bps"] is not None else row["status"])


def section(data):
    pairs = {(r["contrast"], r["target"], r["mode"], r["metric"]): r for r in data["pairs"]}
    intervals = {(r["contrast"], r["target"], r["mode"], r["metric"], r["block_months"]): r
                 for r in data["intervals"]}
    legs = {(r["left"], r["right"], r["metric"]): r for r in data["decomposition"]}
    principal = ("retain/radial", *study.MAIN)
    invested = pairs[*principal, "investment"]
    grown = pairs[*principal, "growth"]
    turn = pairs[*principal, "turnover"]
    labels = dict(PASS="условие выполнено", REJECT="условие отклонено", UNKNOWN="UNKNOWN")
    gate = data["decision"]
    scopes = []
    for mode in feed.MODES:
        for name in study.TARGETS:
            p = ("retain/radial", name, mode)
            a, b, c = (pairs[*p, metric] for metric in study.METRICS)
            scopes.append(f'| {name} | {mode} | {show(a, divisor=100)} | {show(b)} | '
                          f'{show(c, divisor=100)} | {a["strict_beyond_tolerance"]} / {a["pairs"]} | {b["pairs"]} |')
    controls = []
    for name in study.CONTROLS:
        p = ("robust/control", name, "delayed")
        observed = pairs[*p, "growth"]
        controls.append(f'| {name} | {show(pairs[*p, "growth"])} | {ci(intervals[*p, "growth", 6])} | '
                        f'{show(pairs[*p, "turnover"], divisor=100)} | {observed["positive"]} / {observed["pairs"]} |')
    splitting = []
    for left, right in (*study.LEGS[1:], study.LEGS[0]):
        cells = " | ".join(show(legs[left, right, m]) for m in study.COMPONENTS)
        splitting.append(f"| {left} минус {right} | {cells} | {legs[left, right, 'price']['pairs']} |")
    risk = []
    for r in data["risk"]:
        tail = show(r, "lower_5_bps")
        if r["lower_5_bps"] is None and r["pairs"] and r["negative"] >= r["tail_mass_months"]:
            tail += ", знак минус"
        risk.append(f'| {r["method"]} | {tail} | {r["negative"]} / {r["pairs"]} | '
                    f'{fmt(None if r["negative_share"] is None else 100 * r["negative_share"], 2)} |')
    lengths = [
        f'| {length} | {ci(intervals[*principal, "investment", length], 100)} | '
        f'{ci(intervals[*principal, "growth", length])} |' for length in report.BLOCKS
    ]
    late = next(r for r in data["late"] if (r["contrast"], r["target"], r["mode"], r["metric"]) == (*principal, "growth"))
    conditional_usd = None if invested["mean_bps"] is None else invested["mean_bps"] * 10
    stop = f'Расчет остановлен с кодом {data["stop"]}\n\n' if data["stop"] else ""
    return f"""# Вложения при задержке выручки

{stop}На {data["scope"]["strict_signals"]} строгих переходах сравнивается одно решение из прежнего состояния H. Тариф и неблагоприятный сдвиг цены равны 10 б.п. на сторону каждый. Для robust при delayed метод retain меняет среднее вложение относительно radial на {show(invested, divisor=100)} п.п. входящего капитала. На условные 100 000 USD это {fmt(conditional_usd, 2)} USD. Положительная разность получена на {invested["positive"]} из {invested["pairs"]} переходов, из них {invested["strict_beyond_tolerance"]} выше численного допуска. Среднее изменение оборота {show(turn, divisor=100)} п.п., лог-роста {show(grown)} б.п. на месяц

В модели проверено {data["strict"]["validated_packages"]} строгих пакетов и {data["strict"]["certified_retains"]} верхних границ retain. В сравнении учтены {data["strict"]["common_refusals"]} переходов с общим отказом от состава

| Цель | Выручка | Разность F, п.п. | Лог-рост, б.п. | Оборот, п.п. | Улучшение F сверх допуска | Пар роста |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(scopes)}

## Расходы, состав и дополнительное вложение

Пакет matched сохраняет то же F, что radial. В первой части разность ценовых вкладов определяется составом при равном объеме акций. Во второй части объем вложения и состав могут меняться вместе. Знак экономии затрат положительный при меньших расходах с учетом смещения цены и комиссии. Каждая строка складывает экономию и ценовой эффект в разность простых множителей. Для таблицы используются даты, где известен исход всех трех пакетов

| Сравнение robust при delayed | Экономия затрат, б.п. | Цена, б.п. | Простой множитель, б.п. | Пар |
| --- | ---: | ---: | ---: | ---: |
{chr(10).join(splitting)}

Ожидаемая выручка от продаж учитывается в конечной стоимости по номиналу. Возможность потратить ее до покупки зависит от режима кассы. Расходы уже входят в начальный для месячной переоценки капитал A. При равном F часть роста множителя составляет {show(legs["matched", "radial", "multiplier"])} б.п., после дополнительного вложения и перераспределения добавляется {show(legs["retain", "matched", "multiplier"])} б.п.

## Хвост и условия продолжения

Среднее нижних 5% лог-ростов использует дробную массу крайнего наблюдения. Масса хвоста равна {fmt(data["risk"][0]["tail_mass_months"], 1)} месяца. Доля отрицательных месяцев рассчитана по общей поддержке трех пакетов robust при delayed

| Метод | Нижние 5%, б.п. | Отрицательные месяцы | Доля, % |
| --- | ---: | ---: | ---: |
{chr(10).join(risk)}

Парные 95%-е интервалы для robust при delayed основаны на 10 000 круговых выборок календарных месяцев

| Блок, мес. | Разность F, п.п. | Разность лог-роста, б.п. |
| ---: | ---: | ---: |
{chr(10).join(lengths)}

Основной допуск требует нижней границы F выше нуля и нижней границы лог-роста строго выше минус {fmt(data["threshold_bps"])} б.п. Результат - {labels[gate["advance"]]}. Для превосходства по росту нужна положительная нижняя граница и средний эффект не ниже {fmt(data["threshold_bps"])} б.п. Результат - {labels[gate["growth_superiority"]]}

| Контроль после retain при delayed | Лог-рост robust минус контроль, б.п. | 95% ДИ, 6 мес. | Оборот, п.п. | Положительных разностей / пар |
| --- | ---: | ---: | ---: | ---: |
{chr(10).join(controls)}

Для добавочного вклада бустинга положительный критерий нужен в обеих парах. Результаты против history и half - {labels[gate["ml_vs_history"]]} и {labels[gate["ml_vs_half"]]}. Совместный результат - {labels[gate["ml"]]}

В позднем окне для главной пары известно {late["pairs"]} исходов, еще {late["unknown"]} несравнимы. WITHHELD обозначает итог, публикация которого могла бы выделить малую группу по разности. Результат относится к одношаговым пробам на истории разработки. Независимое подтверждение и годовой риск имеют статус UNKNOWN, фактическое исполнение STOP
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
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R137_DATA")
    main(*map(Path, sys.argv[1:]))
