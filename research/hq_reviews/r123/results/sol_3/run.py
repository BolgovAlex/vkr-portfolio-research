"""Офлайн-воспроизведение трех поправок Sol 3 и восьми требований"""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from rights import (
    FINDING_FIELDS, SOURCE_FIELDS, UNKNOWN, claims, compare_two_events, entitlement_calendar, findings,
)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summarize(changes, rights, timeline, changes_in_o):
    by_book = defaultdict(list)
    for row in rights:
        by_book[row["year"], row["model"]].append(row)
    books = []
    for (year, model), group in sorted(by_book.items()):
        known = sum((Fraction(row["known_usd"]) for row in group), Fraction(0))
        incomplete = sum(row["amount_usd"] == UNKNOWN for row in group)
        books.append(dict(
            year=year, model=model, claims=len(group), unknown_amounts=incomplete,
            known_rights_usd=str(known), total_rights_usd=UNKNOWN if incomplete else str(known),
            cash_credit_usd="0", actual_receipt=UNKNOWN, spendable=UNKNOWN,
        ))
    return dict(
        scope="R122_US_DEVELOPMENT_RETROSPECTIVE",
        events=len(changes), positions=len(rights),
        rates_known=sum(row["rate"] != UNKNOWN for row in changes),
        record_dates_known=sum(row["record"] != UNKNOWN for row in changes),
        planned_dates_known=sum(row["due"] != UNKNOWN for row in changes),
        matches=dict(sorted(Counter(row["match"] for row in changes).items())),
        due_checkpoints=sum(row["checkpoint"] == "PLANNED_DATE" for row in timeline),
        cash_credit_usd="0", actual_receipt=UNKNOWN, actual_spendable=UNKNOWN,
        trading="STOP", further_lookup_T_2020="STOP", findings=changes, books=books,
        quantity_rate_decomposition=changes_in_o,
    )


def ru_date(when):
    if when == UNKNOWN:
        return UNKNOWN
    year, month, day = when.split("-")
    return f"{day}.{month}.{year}"


def usd(text):
    if text == UNKNOWN:
        return UNKNOWN
    value = Fraction(text)
    decimal = format(Decimal(value.numerator) / Decimal(value.denominator), "f")
    integer, _, tail = decimal.partition(".")
    return f"{integer},{tail.rstrip('0').ljust(2, '0')}"


def section(summary, rights, documents):
    links = {doc["ref"]: doc["url"] for doc in documents}
    terms = "\n".join(
        f"| {row['issuer']} | {ru_date(row['date'])} | {row['match']} | {ru_date(row['ex'])} | "
        f"{ru_date(row['record'])} | {ru_date(row['due'])} | {usd(row['rate'])} |"
        for row in summary["findings"]
    )
    amounts = "\n".join(
        f"| {row['model']} | {row['issue']} | {ru_date(row['date'])} | {row['prior']} | "
        f"{usd(row['old_amount_usd'])} | {usd(row['amount_usd'])} | {ru_date(row['due'])} |"
        for row in sorted(rights, key=lambda row: (row["date"], row["model"]))
    )
    comparison = "\n".join(
        f"| {row['model']} | {row['first_prior']} → {row['second_prior']} | "
        f"{usd(row['first_right_usd'])} → {usd(row['second_right_usd'])} | "
        f"{usd(row['quantity_effect_usd'])} | {usd(row['rate_effect_usd'])} |"
        for row in summary["quantity_rate_decomposition"]
    )
    totals = ", ".join(f"{row['model']} {usd(row['known_rights_usd'])}" for row in summary["books"])
    return f"""# Дивидендные права на восьми входящих остатках в 2021 году

Три объявления применены к обыкновенным акциям в исторической единице. У Realty Income обе даты ex названы в объявлениях. У AT&T объявление устанавливает сумму, дату фиксации и плановую дату выплаты. Связь со строкой модели на 07.10.2021 условна и основана на единственном совпадении дня выплаты 01.11.2021 с датированной подсказкой в закрепленной очереди. Непрерывность исторического обыкновенного выпуска до события остается условием трех применений. [Объявление Realty Income от 13.04]({links['sol_3-a']}), [объявление Realty Income от 18.05]({links['sol_3-b']}), [объявление AT&T от 23.09]({links['sol_3-c']})

| Эмитент | Дата в модели | Связь | Дата ex | Фиксация | Плановая выплата | USD на акцию |
| --- | --- | --- | --- | --- | --- | ---: |
{terms}

В объявлении AT&T серии A и C имеют день выплаты и фиксации, общий с обыкновенным классом. Для серии A указано 312,50 USD на привилегированную и 0,3125 USD на депозитарную акцию, для серии C 296,875 и 0,296875 USD соответственно. Для остатка обыкновенных акций используется 0,52 USD. Биржевая дата ex остается UNKNOWN, в учете сохранена дата модели. [Объявление AT&T]({links['sol_3-c']})

| Книга | Выпуск | Дата в модели | Акции до операций | Прежнее право, USD | Право после поправки, USD | Плановая выплата |
| --- | --- | --- | ---: | ---: | ---: | --- |
{amounts}

Известная часть начислений по этим ключам составила {totals} USD по отдельным книгам. Прежняя полная сумма по каждому из восьми остатков была UNKNOWN, поэтому установлена величина требования и прирост известной части, а разность двух полных оценок остается UNKNOWN. Плановые дни присутствуют в ведомости как наступление срока. Они не подтверждают погашение. Зачисление в кассу равно 0 USD, фактическое получение и доступность суммы для покупок UNKNOWN. Наблюдаемые денежные компоненты и NAV не изменяются этой ведомостью

## Два месяца Realty Income

Если q₁ и q₂ обозначают входящие остатки, а r₁ и r₂ ставки, изменение права равно (q₂ − q₁) × r₁ + q₂ × (r₂ − r₁). У обеих книг с парой остатков право сократилось на 1,88 USD из-за уменьшения количества на восемь акций при неизменной ставке. Разность H и M составляет 0,235 USD в каждом месяце, что соответствует одной акции. Для B в выданной таблице присутствует один остаток

| Книга | Акции в апреле → мае | Право в апреле → мае, USD | Вклад количества, USD | Вклад ставки, USD |
| --- | ---: | ---: | ---: | ---: |
{comparison}

Вывод относится к восьми архивным остаткам модели R122 и ретроспективным условиям трех событий. Для повышения статуса даты ex AT&T нужна отдельная датированная запись по обыкновенной акции. Для проводки денег нужны сведения о погашении требования по каждой книге. T за 2020 год остается вне допуска, новые сделки и прогоны STOP
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    role_dir = Path(__file__).resolve().parent
    documents = json.loads((role_dir / "evidence.json").read_text(encoding="utf-8"))
    shared = args.repo / "research/hq_reviews/r123/shared"
    cases = read_csv(shared / "sol_3.csv")
    positions = read_csv(shared / "sol_3_positions.csv")
    changes = findings(cases, documents)
    rights = claims(cases, positions, changes)
    timeline = entitlement_calendar(rights)
    changes_in_o = compare_two_events(rights, "319")
    summary = summarize(changes, rights, timeline, changes_in_o)

    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "findings.csv", changes, FINDING_FIELDS)
    sources = [{field: doc[field] for field in SOURCE_FIELDS} for doc in documents]
    write_csv(args.out / "sources.csv", sources, SOURCE_FIELDS)
    for name, rows in (("claims", rights), ("calendar", timeline), ("realty_change", changes_in_o)):
        write_csv(args.out / f"{name}.csv", rows, list(rows[0]))
    (args.out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    (args.out / "section.md").write_text(section(summary, rights, documents), encoding="utf-8")


if __name__ == "__main__":
    main()
