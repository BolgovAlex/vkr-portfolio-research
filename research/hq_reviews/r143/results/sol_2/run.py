"""Подготовить открытый итог локальных проб R143"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r143.results.sol_2 import report, study
from r143.results.sol_2.api import CONTROLS
from r143.results.sol_2.report import TABLES


REV = "758f68eccc1d1aaad0a07a5b2ac903feba03ef24"
TASK = Path("research/hq_reviews/r143")


def fmt(value, places=3):
    return f"{value:.{places}f}".replace(".", ",") if value is not None else "UNKNOWN"


def show(row):
    return fmt(row["mean_bps"], 4) if row["mean_bps"] is not None else row["status"]


def section(data):
    scope = data["scope"]
    effects = {(r["control"], r["metric"]): r for r in data["effects"]}
    table = []
    for control in CONTROLS:
        cells = " | ".join(show(effects[control, key]) for key in ("buys", "sells", "total", "shortfall"))
        row = effects[control, "total"]
        table.append(f'| hist минус {control} | {cells} | {row["material_months"]} / {row["months"]} |')
    downside = [
        f'| {r["arm"]} | {show(r)} | {r["losing_months"]} / {r["months"]} |'
        for r in data["losses"]
    ]
    needed = data["necessary_mean_condition"]
    criterion = dict(MEAN_BELOW_REQUIRED="среднее ниже порога", CHECK_INTERVAL="нужна проверка парного интервала",
                     UNKNOWN="UNKNOWN")
    driver = ""
    if (effects["equal", "buys"]["sign"], effects["equal", "sells"]["sign"], effects["equal", "total"]["sign"]) == (
        "NEGATIVE", "POSITIVE", "POSITIVE"
    ):
        driver = ". Для hist относительно equal вклад продаж перекрывает отрицательный вклад покупок"
    lost_counts = {r["arm"]: r["losing_months"] for r in data["losses"]}
    downside_note = ""
    if all(effects[c, "shortfall"]["sign"] == "NEGATIVE" and lost_counts["hist"] > lost_counts[c] for c in CONTROLS):
        downside_note = "\n\nУ hist меньше средняя потеря с учетом всех месяцев и больше месяцев с потерями"
    stop_note = f'Расчет остановлен с причиной {data["stop"]}. Ниже счетчики доступного префикса\n\n' if data["stop"] else ""
    return f"""# Покупки и продажи в результате разовой замены

{stop_note}Сравнение охватывает {scope["months"]} исходных месячных переходов США по счету B с {scope["ready"]} датами выбора бумаг. Доли H определяют только направление hist. Отличимый от точного нуля перенос в одной или обеих группах встречается в {scope["matched"]} месяцах, величина свыше исходного допуска 10⁻¹⁰ - в {scope["material"]}. Средние включают нулевые эффекты, в том числе месяцы без выбора акций

| Пара | Покупки, лог. б.п. | Продажи, лог. б.п. | Всего, лог. б.п. | Разность отрицательных частей, б.п. | Месяцы с ненулевым лог-вкладом сверх допуска |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(table)}

Для каждой группы берется сумма произведений разности конечных долей на месячные изменения цен. Сумма двух групп дает разность месячных множителей. Для перехода к лог-росту оба слагаемых умножаются на один коэффициент. Он равен разности логарифмов, деленной на разность множителей, и 1/G при равных множителях. Сумма покупок, сумма продаж с обязательными выходами и комиссия остаются исходными. Проверены {data["purchase_and_sale_identities"]} парных тождеств{driver}

Практический порог среднего эффекта равен {fmt(data["threshold_bps"])} логарифмического б.п. Для hist относительно equal {criterion[needed["equal"]]}. Для hist относительно base {criterion[needed["base"]]}

## Убыточные месяцы

Размер отрицательной части равен max(0, 1 − G) в долях входящего счета. Среднее включает все месяцы, прибыльные и нулевые дают ноль. Положительная разность означает большую среднюю потерю hist

| Вариант | Средняя отрицательная часть, б.п. | Убыточные месяцы |
| --- | ---: | ---: |
{chr(10).join(downside)}{downside_note}

## Вымышленный пример несовместимых входов

Счет в деньгах покупает две бумаги в долях 0,05 и 0,03. Проба hist покупает 0,06 и 0,02. Комиссия одинакова, 3 б.п. от 0,08. При росте первой бумаги на 25% и нулевом изменении второй сохраненный B закрывается с множителем 1,012476, проба hist - с 1,014976. Доля первой бумаги на следующем входе B равна 0,0625 / 1,012476. Перенос hist дал бы 0,075 / 1,014976

При удержании и росте первой бумаги еще на 20% следующий множитель из сохраненного B равен 1,012346. Если подставить его в продолжение первой пробы hist, получится 1,027507. Удержание состава hist в том же вымышленном примере дало бы 1,029976, потому что на входе другая доля первой бумаги

## Область вывода

В потоке каждый следующий сигнал снова использует сохраненное состояние B. Учебная проверка изменяет исход первой пробы и сверяет прежние входящие доли и цель следующего сигнала. В опубликованных таблицах WITHHELD обозначает среднее, скрытое проверкой поддержки и разностей. Результат относится к одношаговым пробам на истории разработки. Независимое подтверждение и годовой риск имеют статус UNKNOWN, фактическое исполнение STOP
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
    print(data["status"], data["scope"]["months"])


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUT R143_DATA")
    main(*map(Path, sys.argv[1:]))
