"""Дневной счет R121 на всем окне или на дату одной книги."""

import argparse
from collections import Counter
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import END, MODELS
from study import (
    DOCUMENTED, FOCUS, RECORDED, VERSIONS, accounting_controls, accrual_checks, dated_comparison,
    load_income, lot_checks, physical_prefix_checks, read, replay,
)


TASK = Path("research/hq_reviews/r121")
BASE = "cc4eafe8986c973953b151d8acfbf084f313505e"
DAILY = (
    "mode model date status positions prior_positions known_cash_micro cash_unknown opening_known_cash_micro "
    "opening_cash_unknown pending_micro pending_by_date known_rights_micro rights_unknown stock_micro known_stock_micro "
    "unknown_mark_issues nav_micro known_earned_micro known_paid_micro released_micro buy_debit_micro "
    "new_receivable_micro price_micro cost_micro turnover_micro"
)
CONTROL = (
    "model date stock_micro rights_micro earned_micro paid_micro nav_micro cash_micro pending_micro "
    "price_micro cost_micro turnover_micro"
)
FIELDS = {
    "daily": DAILY,
    "focus": DAILY,
    "daily_controls": CONTROL,
    "component_checks": "field match reference_unknown account_unknown mismatch",
    "lot_checks": "model date issue status previous ending",
    "accrual_checks": "mode model origin issue incoming_shares source_shares status",
    "prefix_checks": "mode model asof snapshots transfer_rows last_transfer transfer_rows_on_signal status",
    "blocked_income": "model issue origin case_id prior rate_status due_status settlement_date observed_paid_micro status",
}


def snapshot(repo, model, asof, mode):
    states, keys, _ = replay(repo / TASK / "shared", model, asof, mode, load_income())
    return dict(mode=mode, requested_asof=asof, state=states[-1],
                unresolved_income=[dict(model=row["model"], issue=row["issue"], origin=row["origin"],
                                        case_id=row["case_id"], status=row["status"], settlement_date=row["settlement_date"])
                                   for row in keys if row["accrued_micro"] is None])


def stored_books(repo):
    shared = repo / TASK / "shared"
    income = load_income()
    books, blocked = {}, []
    # Первая ветвь строится в отдельном проходе, не открывая entries.csv
    for mode in VERSIONS:
        for model in MODELS:
            states, keys, _ = replay(shared, model, END, mode, income)
            books[mode, model] = states
            blocked.extend({name: row[name] for name in FIELDS["blocked_income"].split()}
                           for row in keys if row["accrued_micro"] is None)
    return books, blocked, income


def calculate(repo):
    shared = repo / TASK / "shared"
    books, blocked, income = stored_books(repo)
    # Контроли открываются после расчета всех состояний
    daily_control, component_count = accounting_controls(books, read(shared, "controls"))
    lots = lot_checks(books, read(shared, "lot_controls"))
    accruals = accrual_checks(books, read(shared, "accruals"))
    prefixes = physical_prefix_checks(shared, books, income)

    daily = [dict(mode=mode, **row) for (mode, _), states in books.items() for row in states]
    focus = [row for row in daily if row["date"] in FOCUS]
    result = dict(daily=daily, focus=focus, daily_controls=daily_control, component_checks=component_count,
                  lot_checks=lots, accrual_checks=accruals, prefix_checks=prefixes, blocked_income=blocked)
    summary = dict(
        base=BASE, states_by_version={mode: sum(len(books[mode, m]) for m in MODELS) for mode in VERSIONS},
        recorded_controls=component_count, lot_checks=dict(Counter(row["status"] for row in lots)),
        accrual_checks={mode: dict(Counter(row["status"] for row in accruals if row["mode"] == mode)) for mode in VERSIONS},
        prefix_checks=dict(Counter(row["status"] for row in prefixes)),
        no_transfers_on_signal=all(row["transfer_rows_on_signal"] == 0 for row in prefixes),
        comparison_by_model=dated_comparison(books), blocked_income=blocked,
        nav_bridge_mismatches=sum(
            cur["nav_micro"] != prev["nav_micro"] + cur["price_micro"] - cur["cost_micro"] + cur["known_earned_micro"]
            for model in MODELS for prev, cur in zip(books[RECORDED, model], books[RECORDED, model][1:])
            if all(value is not None for value in (cur["nav_micro"], prev["nav_micro"], cur["price_micro"]))
        ),
        restrictions=dict(documentary_terms_T="UNKNOWN", actual_broker_cash="UNKNOWN", broad_market_25_years="UNKNOWN",
                          new_trading="STOP", historical_strict_FE_R43="STOP"),
    )
    return result, summary


def usd(micro):
    if micro is None:
        return "UNKNOWN"
    dollars, part = divmod(abs(micro), 1_000_000)
    decimal = f"{part:06d}".rstrip("0").ljust(2, "0")
    return f'{"-" if micro < 0 else ""}{dollars},{decimal}'


def section(result, summary):
    focus = {(row["mode"], row["model"], row["date"]): row for row in result["focus"]}
    documentary = {(row["model"], row["date"]): row for row in result["daily"] if row["mode"] == DOCUMENTED}
    rows = []
    for day in FOCUS:
        for model in MODELS:
            doc, rec = focus[DOCUMENTED, model, day], focus[RECORDED, model, day]
            cells = (len(doc["positions"]), usd(doc["stock_micro"]), usd(doc["known_cash_micro"]), usd(doc["pending_micro"]),
                     usd(doc["known_rights_micro"]), usd(doc["nav_micro"]), usd(rec["nav_micro"]))
            rows.append("| " + " | ".join(map(str, (day, model, *cells))) + " |")
    exact = sum(row["match"] for row in summary["recorded_controls"])
    blanks = sum(row["reference_unknown"] for row in summary["recorded_controls"])
    october = focus[DOCUMENTED, "H", "2020-10-30"]
    nov = focus[DOCUMENTED, "H", "2020-11-02"]
    sale_day = documentary["B", "2020-12-01"]
    released_day = documentary["B", "2020-12-04"]
    gaps = ", ".join(f'{model} {usd(summary["comparison_by_model"][model]["cash_difference_at_first_micro"])} USD'
                     for model in MODELS)
    return f"""# Дневной счет по сохраненным исполнениям

Каждая из книг H, B и M начинается 31.12.2019 без акций и с 100 000 USD. На открытии в кассу поступает выручка с наступившей датой расчета. В дату исполнения акции списываются по сохраненной продаже, чистая выручка остается отдельным требованием до release. Сумма покупки уже содержит комиссию и уменьшает кассу немедленно. На закрытии оцениваются оставшиеся акции, а погашения прав увеличивают известную кассу после сделок. Известные остатки, касса и ожидаемая выручка сохраняются при неизвестной части прав или денег. Полный NAV в этом случае получает UNKNOWN

Архивная версия совпала с контролем на {summary["states_by_version"][RECORDED]} датах счетов и по {exact} числовым полям. Еще у {blanks} начальных полей контроль отсутствует. Сверены входящие и конечные количества по {summary["lot_checks"].get("MATCH", 0)} строкам лотов. В каждой версии совпало количество акций до торгов для всех {summary["accrual_checks"][RECORDED].get("MATCH", 0)} начислений, включая нулевые. Начальный и последующие остатки получены из движений, а исходный NAV используется только для сверки. [Сохраненные контрольные поля](../../../shared/controls.csv)

| Дата | Книга | Выпусков | Акции, USD | Известная касса по условиям, USD | Выручка к расчету, USD | Известные права по условиям, USD | NAV по условиям, USD | NAV по проводкам, USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(rows)}

На 08.10 в трех книгах сохранялись позиции T с неизвестной ставкой, поэтому полный остаток прав и NAV стали неизвестны. На сигнале 30.10 касса в обеих версиях еще совпадала. Например, у H известная касса составляла {usd(october["known_cash_micro"])} USD, стоимость акций {usd(october["stock_micro"])} USD, известные требования {usd(october["known_rights_micro"])} USD. На открытии 02.11 касса еще совпадала. После исполнения и закрытия разность между архивной и известной кассой по условиям составила {gaps}. У H независимо учтено {usd(nov["known_paid_micro"])} USD других погашений и {usd(nov["new_receivable_micro"])} USD чистых продаж в ожидании расчета. Пропущенная выплата T не финансирует покупки этой сессии

На 30.11 известная касса, позиции и расчеты продолжают вычисляться. Например, в B чистая выручка {usd(sale_day["new_receivable_micro"])} USD по продажам 01.12 оставалась в требованиях до открытия 04.12. В это открытие на ту же величину увеличилась известная касса и одновременно уменьшилась выручка к расчету. Условный NAV при этом остается UNKNOWN. Известная касса ограничивает доступную сумму снизу при возможной дополнительной выплате T

Все {summary["prefix_checks"].get("MATCH", 0)} независимых входных срезов по 30.10 и 30.11 воспроизвели состояния до сигнала. В переданных срезах отсутствовали записи следующих исполнений. Установление ставки T и датированного погашения для версии по условиям остаются отдельными задачами. Проводки R68 принадлежат архивной модели. Факт реальной сделки, банковское зачисление и многолетний результат широкого рынка остаются UNKNOWN. Новый торговый цикл и прежний строгий опыт FE сохраняют STOP
"""


def json_exact(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    raise TypeError(f"Недопустимый тип результата: {type(value).__name__}")


def csv_value(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return value


def write_result(repo, output):
    result, summary = calculate(repo)
    summary["input_manifest_sha256"] = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    for name, fields in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: csv_value(value) for key, value in row.items()} for row in result[name])
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True, default=json_exact) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(result, summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--model", choices=MODELS)
    parser.add_argument("--asof")
    parser.add_argument("--income", choices=VERSIONS, default=DOCUMENTED)
    args = parser.parse_args()
    if args.model is not None or args.asof is not None:
        if args.model is None or args.asof is None or args.output is not None:
            parser.error("Для состояния нужны --model и --asof, без папки результатов")
        print(json.dumps(snapshot(args.repo, args.model, args.asof, args.income), ensure_ascii=False, sort_keys=True, indent=2))
    elif args.output is None:
        parser.error("Укажи папку результатов или книгу и дату")
    else:
        write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
