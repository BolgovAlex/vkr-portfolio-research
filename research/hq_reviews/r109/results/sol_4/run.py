"""Публичный повтор R109 Sol 4 по закрепленным журналам TEST."""

import argparse
import csv
import gzip
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from execution_costs import (
    FLOW_FIELDS, LEDGER_FIELDS, MICRO_PER_USD, ORDER_FIELDS, PREVIOUS_FIELDS, analyze,
)

R109 = Path("research/hq_reviews/r109")
BASE = "d042b073f8d306273fe76b5fc277120c8381c998"


def read_rows(path, counters):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as file:
        for record in csv.DictReader(file):
            for field in ("step", *counters):
                value = record.get(field)
                if value in ("", None):
                    record[field] = None
                else:
                    try:
                        record[field] = int(value)
                    except (TypeError, ValueError) as error:
                        raise ValueError(f"STOP недопустимое числовое поле {field}") from error
            yield record


def write_csv(out, name, rows):
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        blank_fields = {"steps": {"required", "confirmed"}, "examples": {"price", "quote_gap_cents"}}.get(name, set())
        for row in rows:
            writer.writerow({
                field: ("" if field in blank_fields else "UNKNOWN") if value is None else value
                for field, value in row.items()
            })


def summarize(tables, root):
    phase = {side: Counter() for side in ("BUY", "SELL")}
    mandatory = Counter()
    for row in tables["flows"]:
        side = row["side"]
        phase[side].update({k: row[k] for k in FLOW_FIELDS})
        if row["obligation"] == "REQUIRED":
            mandatory.update({k: row[k] for k in ("sent_rows", "sent_shares", "price_reject_rows", "price_reject_shares")})
    p = R109 / "sol_4.sha256"
    steps = tables["steps"]
    return {
        "base_sha": BASE, "source_manifest": p.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / p).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "evidence": "SYNTHETIC_ONLY",
        "money_unit": "micro_USD", "price_unit": "cent", "quantity_unit": "share",
        "source_steps": len(steps), "source_order_rows": tables["input_order_rows"], "chains": len(tables["costs"]),
        "steps_by_gate": dict(sorted(Counter(row["gate"] for row in steps).items())),
        "known_model_stop_steps": sum(row["action"] == "STOP" for row in steps),
        "zero_turnover_steps": sum(not row["mark_value"] for row in steps),
        "phase_totals": phase, "mandatory_sales": mandatory,
        "chain_costs": [row for row in tables["rates"] if row["side"] == "ALL"],
        "combined_price_buckets": [row for row in tables["price_buckets"]
                                   if row["model"] == "ALL" and row["side"] == "ALL"],
        "previous_next_mark_value": "UNKNOWN", "previous_next_cost_bp": "UNKNOWN",
        "real_execution_probability": "UNKNOWN", "real_order_book_depth": "UNKNOWN",
        "market_run": "STOP", "market_years_completed": 0,
    }


def _int(value):
    return f"{value:,}".replace(",", " ")


def _decimal(value, digits=2):
    if value is None:
        return "UNKNOWN"
    f = Fraction(value)
    decimal = Decimal(f.numerator) / Decimal(f.denominator)
    return f"{decimal:,.{digits}f}".replace(",", " ").replace(".", ",")


def _usd(micro):
    return _decimal(Fraction(micro, MICRO_PER_USD))


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def render_section(summary, tables):
    rows = summary["chain_costs"]
    buys, sells = (summary["phase_totals"][side] for side in ("BUY", "SELL"))
    mandatory = summary["mandatory_sales"]
    n_sell_fail = summary["steps_by_gate"]["SALE_FAILED"]
    best = min(rows, key=lambda row: Fraction(row["total_cost_bp_exact"]))
    worst = max(rows, key=lambda row: Fraction(row["total_cost_bp_exact"]))
    grid = []
    for row in rows:
        grid.append(_row(row["model"], row["budget"], _usd(row["gross"]),
                         _decimal(row["turnover_nav_pct_exact"]), _usd(row["fee"]), _usd(row["slippage"]),
                         _decimal(row["slippage_pct_exact"], 5), _decimal(row["slippage_bp_exact"], 3),
                         _usd(row["total_cost"]), _decimal(row["total_cost_bp_exact"], 3)))
    costs = "\n".join(grid)

    stages = []
    for label, rows_key, shares_key in (
        ("Исходная подача после кассовой проверки", "initial_rows", "initial_shares"),
        ("Сокращено ради лимитов", "limit_cut_rows", "limit_cut_shares"),
        ("Заблокировано из-за отсутствия гарантии", "no_guarantee_rows", "no_guarantee_shares"),
        ("Условно разрешено", "conditional_rows", "conditional_shares"),
        ("Отменено до подачи из-за продажи", "sale_cancel_rows", "sale_cancel_shares"),
        ("Отправлено", "sent_rows", "sent_shares"),
        ("Отклонено по цене", "price_reject_rows", "price_reject_shares"),
        ("Исполнено", "filled_rows", "filled_shares"),
    ):
        stages.append(_row(label, _int(buys[rows_key]), _int(buys[shares_key]),
                           _int(sells[rows_key]), _int(sells[shares_key])))
    phases = "\n".join(stages)

    labels = {"LT_10": "< 10", "10_25": "10 - <25", "25_50": "25 - <50", "GE_50": "≥ 50"}
    grid = []
    for row in summary["combined_price_buckets"]:
        grid.append(_row(labels[row["bucket"]], _int(row["sent_rows"]),
                         _decimal(Fraction(row["touch_share_exact"]) * 100), _int(row["price_reject_rows"]),
                         _decimal(Fraction(row["price_reject_share_exact"]) * 100), _int(row["adverse_fill_rows"]),
                         _decimal(row["adverse_fill_bp_exact"], 3), _decimal(row["effective_cap_bp_exact"], 3)))
    buckets = "\n".join(grid)

    sample = {(row["budget"], row["key"]): row for row in tables["examples"]}
    low, high, required = sample["0", "T001"], sample["0", "T005"], sample["1", "T061"]
    failed_step = next(row for row in tables["steps"] if (row["model"], row["budget"], row["step"]) == ("H", "1", 32))
    lower = _decimal(low["quote_gap_bp_exact"], 4)
    higher = _decimal(high["quote_gap_bp_exact"], 4)
    return f"""# Исполнение по лимиту и издержки в учебной ленте R109

Двенадцать цепочек TEST по 600 шагов используют вымышленные цены. Сравнение ведется на одинаковых шагах собственной траектории каждой политики. Во всех суммах по цепочкам совпадающие учебные цены могут учитываться несколько раз в разных режимах. Блоки TEST измеряют работу программы

## От исходной подачи до исполнения

| Фаза | Строки покупок | Акции покупок | Строки продаж | Акции продаж |
| --- | ---: | ---: | ---: | ---: |
{phases}

Учет знака ведется до разбивки по сторонам. По каждой стороне количество исходной подачи равно сумме сокращенных ради лимитов, заблокированных из-за отсутствия гарантии, отмененных из-за продажи, отклоненных по цене и исполненных акций. Для строк это равенство использует только заявки, полностью снятые на соответствующей фазе. Частично сокращенная строка остается в следующей фазе. Из {_int(buys['limit_cut_rows'])} сокращенных строк покупок {_int(buys['limit_cut_to_zero_rows'])} сняты полностью

Из {_int(mandatory['sent_rows'])} поданных обязательных продаж {_int(mandatory['price_reject_rows'])} не прошли цену. Это затронуло {_int(n_sell_fail)} шагов. В H с бюджетом 1 на шаге 32 продажа {required['key']} на {abs(required['sent'])} акций получила предложение {required['price']} центов при лимите {required['limit']}. Цена оказалась ниже лимита. После сокращений было условно разрешено {_int(failed_step['sale_cancel_shares'])} акций покупок, весь объем отменен до подачи. При этом по другим заявкам на шаге осталось {_int(failed_step['filled_shares'])} исполненных акций продаж. [Строки примера](examples.csv)

## Оборот и издержки

Для подписанного исполненного количества q, сигнальной отметки m и цены сделки p в центах валовой оборот равен Σ|q|p, объем по отметкам равен Σ|q|m. Знаковое проскальзывание равно Σq(p − m). Положительная сумма ухудшает счет. Центовые суммы умножаются на 10 000 для перевода в миллионные USD. Комиссия составляет 3 миллионных USD на цент оборота. Суммарные издержки равны комиссии плюс проскальзывание

Доля издержек считается от суммы объемов по отметкам исполненных количеств. Для процентов отношение умножается на 100, для б.п. на 10 000. Двусторонний оборот в процентах по периоду равен сумме абсолютных сделок по ценам исполнения, деленной на сумму NAV до решения по всем шагам этого периода, включая нулевые. Из {_int(summary['source_steps'])} шагов {_int(summary['zero_turnover_steps'])} имели нулевой оборот. Их доля издержек UNKNOWN

| Модель | Бюджет | Оборот, USD | Оборот / сумма NAV, % | Комиссия, USD | Проскальзывание, USD | Проскальзывание, % | Проскальзывание, б.п. | Издержки, USD | Издержки, б.п. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{costs}

Суммарные издержки в 12 цепочках лежат между {_decimal(best['total_cost_bp_exact'], 3)} б.п. у {best['model']} {best['budget']} и {_decimal(worst['total_cost_bp_exact'], 3)} б.п. у {worst['model']} {worst['budget']}. В заданных учебных ценах благоприятное проскальзывание перевешивает комиссию на исполненных объемах. Отказанные предложения и отмены не образуют сделок. В [разрезе покупки и продажи](rates.csv) есть доли в процентах и б.п., нулевые шаги и крайние шаги по проскальзыванию. [Условные исходы](outcomes.csv) разделяют допуск после фазы продаж и отклонение цены

С предыдущим NEXT сравнимы абсолютный оборот, комиссия, проскальзывание и доля оборота к сумме NAV на тех же шагах. В NEXT отсутствует объем по сигнальным отметкам. Например, покупка и продажа по 20 USD с двумя отметками 20,00 USD дают тот же оборот и нулевое знаковое проскальзывание, что и при двух отметках 19,99 USD. Объем по отметкам составит 40,00 и 39,98 USD соответственно. Доля издержек NEXT UNKNOWN. После расхождения позиций сравнение охватывает весь путь счета. [Сравнение с NEXT](next_comparison.csv)

## Цена шага в центах

Для положительной отметки m в центах допустимое неблагоприятное отклонение составляет k = floor(m/1000) центов. Лимит покупки равен m + k, продажи m − k. Достижимая граница отклонения равна 100k/m процентов или 10 000k/m б.п. Для заданных целых предложений условие d ≤ k равносильно 1 000d ≤ m, где d - неблагоприятное отклонение в целых центах. Округление выражает максимально доступную ступень номинального лимита 10 б.п. На отметках ниже 10 USD доступная ступень равна нулю. Касание означает равенство предложения лимиту. В таблице доли касания и отказа рассчитаны по отправленным строкам. Отклонение неблагоприятных исполнений в б.п. взвешено по их объему по отметкам. Эффективный лимит взвешен по объему отправленных заявок по отметкам

| Отметка, USD | Отправлено строк | Касания, % | Отказы | Отказы, % | Неблагоприятных исполнений | Их отклонение, б.п. | Эффективный лимит, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{buckets}

В нижней корзине все 291 касание пришлось на саму отметку. Прибавка к цене покупки или уступка на продаже на один цент уже выходит за лимит. На нулевом шаге H с бюджетом 0 у двух покупок предложение на один цент выше отметки. При {_usd(low['mark'] * 10_000)} USD это {lower} б.п., лимит равен отметке и заявка отклонена. При {_usd(high['mark'] * 10_000)} USD это {higher} б.п., предложение касается целочисленного лимита и вся заявка исполнена. [Корзины по сторонам и цепочкам](price_buckets.csv), [исходные шаги и сверка](steps.csv)

Условные цены и правило «все или ничего» описывают один искусственный эксперимент. Очереди, глубина стакана и вероятность исполнения требуют рыночных наблюдений. Эти величины UNKNOWN. Рыночный расчет STOP, пройденных лет на американском рынке по этому расчету нет
"""


def run(root, out):
    base = root / R109 / "shared"
    tables = analyze(
        read_rows(base / "ledger.csv", LEDGER_FIELDS),
        read_rows(base / "orders.csv.gz", ORDER_FIELDS),
        read_rows(base / "previous.csv", PREVIOUS_FIELDS),
    )
    summary = summarize(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if isinstance(rows, list):
            write_csv(out, name, rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
