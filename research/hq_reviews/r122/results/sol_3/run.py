"""Публикационный расчет по закрепленным проекциям R122"""

import argparse
import csv
import json
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import UNKNOWN
from audit import audit


def csv_cell(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, bool):
        return int(value)
    return value


def json_value(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, list):
        return [json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    return value


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: csv_cell(value) for key, value in row.items()} for row in rows)


def summarize(daily, claims, books):
    days = {(row["year"], row["model"], row["date"]): row for row in daily}
    known_issues = {
        (row["year"], row["model"], row["origin"], row["issue"]): row for row in claims
    }
    gaps = [
        row for row in daily
        if row["earned_usd"] is None and row["observed_other_minus_known_usd"] not in (0, None)
    ]
    first = min((row["year"], row["date"]) for row in gaps) if gaps else None
    evidence = [
        dict(day=row, claims=[known_issues[row["year"], row["model"], row["date"], issue]
                              for issue in row["missing_issues"].split("|")])
        for row in gaps if (row["year"], row["date"]) == first
    ]
    focus = {
        "B_2019_137": {
            "claim": known_issues["2019", "B", "2019-02-13", "137"],
            "ex_day": days["2019", "B", "2019-02-13"],
            "planned_day": days["2019", "B", "2019-03-01"],
        },
        "H_2020_249": {
            "claim": known_issues["2020", "H", "2020-12-14", "249"],
            "ex_day": days["2020", "H", "2020-12-14"],
            "fresh_2021_anchor": days["2021", "H", "2020-12-31"],
        },
        "H_2020_same_day_exit_97": known_issues["2020", "H", "2020-08-03", "97"],
        "first_unexplained_day": evidence,
    }
    return dict(
        scope="R70_RECORDED_MODEL_DEVELOPMENT",
        new_trading_path="STOP", actual_settlement_date=UNKNOWN, actual_spendable=UNKNOWN,
        inventory_basis="R122_FIXTURE_NO_CORPORATE_QUANTITY_ADJUSTMENTS",
        calendar_rows=len(daily), claims=len(claims), books=books,
        daily_status=dict(sorted(Counter(row["status"] for row in daily).items())),
        schedule_status=dict(sorted(Counter(row["schedule"] for row in claims).items())),
        documented_fix_rows=sum(row["documented_fix_rows"] for row in books),
        focus=focus,
    )


def usd(value):
    if value is None:
        return UNKNOWN
    amount = Decimal(value.numerator) / Decimal(value.denominator)
    number = format(amount, "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    integral, _, fractional = number.partition(".")
    return f"{integral},{fractional.ljust(2, '0')}"


def section(summary):
    focus = summary["focus"]
    correction_137 = focus["B_2019_137"]
    correction_249 = focus["H_2020_249"]
    claim_137 = correction_137["claim"]
    claim_249 = correction_249["claim"]
    due_137 = correction_137["planned_day"]
    sale_97 = focus["H_2020_same_day_exit_97"]
    first = focus["first_unexplained_day"]
    first_h = next(item for item in first if item["day"]["model"] == "H")
    claim_274 = next(row for row in first_h["claims"] if row["issue"] == "274")
    first_gaps = ", ".join(
        f"{item['day']['model']} {usd(item['day']['observed_other_minus_known_usd'])}" for item in first
    )
    books = "\n".join(
        f"| {book['year']} | {book['model']} | {usd(book['known_earned_usd'])} | "
        f"{usd(book['observed_other_usd'])} | {usd(book['observed_other_minus_known_usd'])} | "
        f"{book['unknown_earned_days']} |"
        for book in summary["books"]
    )
    return f"""# Начисление дивидендных прав на входящие позиции

Для девяти условных книг R70 за 2019-2021 годы расчет умножает ставку денежного события на количество акций, с которым книга вошла в сессию. При продаже в эту сессию право сохраняется. Например, у H 03.08.2020 входящий остаток выпуска 97 составлял {sale_97['prior']} акций, остаток после операций был нулевым, а начисление по ставке {usd(sale_97['rate_usd_per_prior_share'])} USD составило {usd(sale_97['nominal_usd'])} USD

Дневная сверка складывает изменение отчетных требований, изменение кассы и выручки к расчету, затем вычитает чистый поток записанных исполнений с комиссиями. Так погашение требования с одновременным зачислением денег сокращает сумму требований и увеличивает кассу на ту же величину. Агрегат служит сверкой расчета прав и не устанавливает даты погашения по отдельным выпускам

| Год | Книга | Известные начисления, USD | Отчетный поток после учета сделок, USD | Превышение потока над известной суммой, USD | Дней с неизвестным начислением |
| --- | --- | ---: | ---: | ---: | ---: |
{books}

Из {summary['calendar_rows']} состояний {summary['daily_status']['MATCH']} совпали на полном наборе начислений, включая девять начальных дат с нулевым потоком. Для {summary['daily_status']['UNKNOWN']} состояний начисление осталось UNKNOWN. Превышение отчетного потока над известной частью измеримо и в этих случаях, но не определяет ставку или срок отдельного события

Поправка по выпуску 137 у B 13.02.2019 добавляет к известной сумме {usd(claim_137['nominal_usd'])} USD на {claim_137['prior']} акций по ставке {usd(claim_137['rate_usd_per_prior_share'])} USD. В день начисления на ту же сумму выросли отчетные требования. На плановую дату 01.03.2019 отчетные требования уменьшились на {usd(-due_137['observed_delta_rights_usd'])} USD, а касса и выручка к расчету в сумме после учета сделок выросли на {usd(due_137['observed_nontrade_cash_sales_usd'])} USD. Эти агрегаты оставляют погашение именно выпуска 137 в статусе UNKNOWN

У H 14.12.2020 поправка по выпуску 249 добавляет к известной сумме {usd(claim_249['nominal_usd'])} USD на {claim_249['prior']} акций по ставке {usd(claim_249['rate_usd_per_prior_share'])} USD. С учетом второго выпуска дневное начисление составило {usd(correction_249['ex_day']['earned_usd'])} USD, изменение отчетных требований составило {usd(correction_249['ex_day']['observed_delta_rights_usd'])} USD, а касса и выручка к расчету в сумме после учета сделок выросли на {usd(correction_249['ex_day']['observed_nontrade_cash_sales_usd'])} USD. Плановая дата 08.01.2021 выходит за границу книги 2020 года. У отдельной книги старта 2021 года на начальную дату 31.12.2020 остаток требований равен {usd(correction_249['fresh_2021_anchor']['observed_rights_usd'])} USD. В очереди {summary['schedule_status']['AFTER_BOOK']} требований с датой за границей собственной книги и еще {summary['schedule_status']['AFTER_S04_WINDOW']} с известными суммами за границей покрытия S04 без точной даты

Первая необъясненная часть наблюдается 31.05.2019. У H на входе {claim_274['prior']} акций выпуска 274, ставка и срок UNKNOWN. В трех книгах превышение отчетного потока над известным начислением равно {first_gaps} USD и целиком приходится на рост отчетных требований. Для продолжения расчета нужны ставка на историческую акцию и срок по выпуску 274, а для признания доступных денег нужно отдельное свидетельство расчетов книги

Проверка опирается на условные входящие остатки из fixture, построенные из записанных исполнений без поправок количества по корпоративным событиям. В общей программе источником остатков служит дневная ведомость позиций. Три старта разделены. Фактические выплаты и расходуемость денег UNKNOWN, допуск к новым траекториям STOP
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    daily, claims, books = audit(args.repo / "research/hq_reviews/r122/shared")
    summary = summarize(daily, claims, books)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("daily", daily), ("claims", claims), ("books", books)):
        write_csv(args.out / f"{name}.csv", rows)
    (args.out / "summary.json").write_text(
        json.dumps(json_value(summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    (args.out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
