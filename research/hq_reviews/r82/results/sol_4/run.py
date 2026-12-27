"""Воспроизводит статические и отдельные вымышленные материалы R82 Sol 4"""

import argparse
import csv
import hashlib
import sys
from decimal import Decimal
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from static_analysis import write_static
from synthetic import ROOT_REL, YEARS, write_json, write_synthetic


BASE_SHA = "5f48def0e203157db950e670252e2c42d7cca26e"
MANIFEST_SHA = "459588d92a356082cc66f8cfc8fa813a7374989c75109fa6f5f1cdfe66ae850e"


def verify_inputs(root):
    manifest = root / ROOT_REL / "sol_4.sha256"
    payload = manifest.read_bytes()
    if hashlib.sha256(payload).hexdigest() != MANIFEST_SHA:
        raise ValueError("Изменилась закрепленная опись входов Sol 4")
    for line in payload.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        if hashlib.sha256((root / relative).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Изменился закрепленный вход {relative}")


def section(report, path):
    static = report["static"]
    starts = static["starts"]
    example = static["example"]
    known_dollars = Decimal(example["net_micro"]) / 1_000_000
    with (path.parent / "gaps.csv").open(encoding="utf-8", newline="") as handle:
        gaps = list(csv.DictReader(handle))
    first_active = next(row for row in gaps if row["phase"] == "CLOSE" and row["active"] == "1")
    s19 = report["synthetic"]["starts"]["2019"]["H"]
    s21 = report["synthetic"]["starts"]["2021"]["H"]
    rows = [
        ("Отметки сигнала без цены, из 192 активных", "unknown_active_mark_keys"),
        ("Первые закрытия без цены, из 192 активных", "unknown_active_first_close_keys"),
        ("Совпавшие пробелы сигнала и первого закрытия для ранее активных", None),
        ("Дневные ключи без цены, из 4 032 активных", "unknown_active_close_keys"),
        ("Сессии с пробелом хотя бы у одной из 16 активных, из 252", "incomplete_active_close_days"),
        ("Дневные ключи без цены на накопительном составе", "cumulative_price_keys"),
        ("Сессии с пробелом на накопительном составе, из 252", "incomplete_cumulative_close_days"),
        ("Известная чистая сумма условной продажи, из 4 032 ключей", "known_net_keys"),
        ("Цена известна и деньги доступны к сигналу, из 4 032 ключей", "known_and_available_keys"),
        ("Дни, когда все 16 сумм известны и доступны к сигналу, из 252", "all_net_known_and_yes_days"),
        ("Доступность к сигналу по дате расчета T+2, из 252", "yes_at_t2"),
        ("Доступность к сигналу по первому открытию после T+2, из 252", "yes_at_open"),
        ("Дата расчета и дата доступности внутри года, из 252", "within_year"),
    ]
    with (path.parent / "first_close.csv").open(encoding="utf-8", newline="") as handle:
        matched = {year: 0 for year in YEARS}
        for row in csv.DictReader(handle):
            matched[row["year"]] += int(row["missing_both_cumulative"])
    derived = {
        None: matched,
        "known_and_available_keys": {year: starts[year]["known_net_keys_by_access"]["YES"] for year in YEARS},
        "cumulative_price_keys": {year: f'{starts[year]["unknown_cumulative_close_keys"]} / {starts[year]["cumulative_close_keys"]}'
                                  for year in YEARS},
        "yes_at_t2": {year: starts[year]["settlement_days_by_access"]["YES"] for year in YEARS},
        "yes_at_open": {year: starts[year]["days_by_access"]["YES"] for year in YEARS},
        "within_year": {year: f'{starts[year]["settlement_inside_year_days"]} / {starts[year]["access_inside_year_days"]}'
                        for year in YEARS},
    }
    table_rows = []
    for label, key in rows:
        left, right = (derived[key][year] if key in derived else starts[year][key] for year in YEARS)
        table_rows.append(f"| {label} | {left} | {right} |")
    table = "\n".join(table_rows)
    text = f"""# Цена, обязательная продажа и доступность выручки

На каждом старте проверены 12 сигналов и 252 закрытия. Для дневной цены состав задается последним строго более ранним сигналом. Поэтому закрытие на дату нового сигнала относится к прежнему окну. Среди 16 активных выпусков на каждом сигнале и первом закрытии цена известна во всех 24 окнах. Покрытие ухудшается, если требовать цену всех выпусков, ранее входивших в состав. В отчете оба множества используются как границы потребности в данных. Фактическая потребность зависит от остатков и подач конкретного счета

| Показатель | 2019 | 2021 |
|---|---:|---:|
{table}

Пробел в отметке сигнала блокирует оценку положительного остатка. Лимит покупки требует отметки, когда выпуск активен и целевое количество увеличивается. Лимит продажи требует ее при сокращении положительной позиции, включая выход выбывшего выпуска. На закрытии котировка нужна для оценки входящих акций и для проверки цены каждой поданной заявки. Нулевой остаток без заявки снимает эту зависимость. В `gaps.csv` сохранены статус, причина, условие и интервал от последней доступной записи. Например, у {first_active['security_id']} на закрытии {first_active['date']} отмечен {first_active['reason']}, предыдущее доступное закрытие {first_active['previous_available']}. При входящем остатке это первое неподтвержденное поле на этой дате, старую цену через пробел не переносим

Для условной продажи одной акции по цене C в центах чистая сумма равна 9 997 × C миллионных USD. Сначала отсчитываются два расчетных дня строго после сделки. Деньги доступны на первом торговом открытии строго после второго расчетного дня. К сигналу на закрытии того же дня они уже доступны. Пустая сумма при неизвестной цене сохраняется независимо от календарного ответа. Без следующего сигнала строка получает `NO_DECISION`, а даты расчета и доступности сохраняются отдельно

На обоих стартах сравнение по дате T+2 завышает доступность на 11 сессий и 176 активных ценовых строк в каждом году. Например, условная продажа {example['security_id']} на закрытии {example['date']} дает {known_dollars:.6f} USD после комиссии. Расчетная дата {example['settlement']} совпадает со следующим сигналом, а доступность наступает {example['available']} после выходных и нерабочего понедельника. В каждом году среди 249 сроков внутри календаря 245 равны трем торговым сессиям, четыре требуют четвертой. Например, после сделки 07.10.2021 расчетная дата 12.10, доступность 13.10. Сессия 11.10 относится к торговому календарю и отсутствует в расчетном. В календарных днях лаг составляет от трех до шести

В вымышленной ленте `close` проверен на обоих календарях отдельно по меткам H, B и M. На каждом из шести входов обработано 252 закрытия, из них {s19['sessions_without_orders']} без заявок. При 312 купленных и 176 проданных акциях комиссия составила {Decimal(s19['fees_micro']) / 1_000_000:.3f} USD. Первая обязательная продажа прошла {s19['first_sale']} и {s21['first_sale']}, выручка стала доступна {s19['first_availability']} и {s21['first_availability']}. В первой партии с продажами один выпуск выбыл полностью, еще 15 продали по одной акции при уменьшении заданной позиции. При искусственном лимите и исходном Close 10 USD один неблагоприятный тик равен 10 б.п. Покупка выше лимита и продажа ниже лимита не исполняются. На самом лимите обе стороны проходят. При отказе обязательной продажи остаток сохраняется и блокирует следующее решение, пока выход не подтвержден. При пропуске цены после исполненной покупки `close` возвращает `UNKNOWN` по конкретной отметке, с последним подтвержденным днем в `synthetic_cases.json`

Допуск рыночного расчета `NOT_GRANTED`. Двенадцать окон задают календарь, условный Close дает цену для статической оценки. Фактическое исполнение, объем в аукционе и состояние будущего счета остаются неизвестными. В разрешенной ценовой описи есть только счетчик событий. Сопоставление с конкретным дивидендом выполняется после соединения таблицы Sol 3 по году, исходному сигналу, дате и выпуску
"""
    path.write_text(text, encoding="utf-8")


def run(root, out):
    verify_inputs(root)
    out.mkdir(parents=True, exist_ok=False)
    result = {"role": "sol_4", "base_sha": BASE_SHA, "inputs_sha256": MANIFEST_SHA, "market_admission": "NOT_GRANTED",
              "static": write_static(root, out), "synthetic": write_synthetic(root, out)}
    write_json(out / "summary.json", result)
    section(result, out / "section.md")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
