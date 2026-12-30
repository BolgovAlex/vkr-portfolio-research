"""Детерминированная сдача журнала требований R123 Sol 2."""

import argparse
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import calculate


TASK = Path("research/hq_reviews/r123")
BASE = "75148d3f15b80cf04ebf7375c13c5d35356c67da"
DAILY = (
    "year model date known_open open_total known_due due_total known_not_due not_due_total known_undated "
    "unknown_amounts unknown_dates available_for_purchases"
)
KEYS = (
    "year model date issue prior rate amount due corrected stage_at_accrual first_due_close last_close "
    "stage_at_last_close remaining_nominal archive_target settlement_evidence available_for_purchases"
)
FIELDS = {
    "daily_schedule": DAILY,
    "claim_keys": KEYS,
    "year_end": DAILY + " after_window_keys known_after_window after_window_total",
    "after_window": KEYS,
    "sensitivity_b": "scenario " + DAILY + " focus_issue origin focus_rate focus_amount focus_due focus_stage",
    "unconfirmed_h": DAILY,
    "prefix_checks": "year model through dates withheld_claims status",
}


def usd(value):
    if value == "UNKNOWN":
        return value
    money = Fraction(value)
    scaled = money * 1_000_000
    if scaled.denominator != 1:
        return str(money)
    dollars, part = divmod(abs(scaled.numerator), 1_000_000)
    decimal = f"{part:06d}".rstrip("0").ljust(2, "0")
    prefix = "-" if scaled < 0 else ""
    return f"{prefix}{dollars},{decimal}"


def section(summary):
    changes = []
    labels = {"BASE": "Исходные условия", "RATE_HIDDEN": "Ставка скрыта", "DUE_HIDDEN": "Срок скрыт"}
    base = {}
    for row in summary["reference_b_sensitivity"]:
        if row["scenario"] == "BASE":
            base[row["date"]] = row
        if row["date"] not in ("2019-02-13", "2019-03-01"):
            continue
        figures = (row["open_total"], row["known_due"], row["due_total"], row["known_undated"])
        changes.append(f'| {labels[row["scenario"]]} | {row["date"]} | ' +
                       " | ".join(usd(value) for value in figures) + " |")
    h = next(row for row in summary["h_unconfirmed_window"] if row["date"] == "2019-05-31")
    year_rows = []
    for row in summary["year_end"]:
        year_rows.append(f'| {row["year"]} | {row["model"]} | {usd(row["known_open"])} | {usd(row["known_due"])}'
                         f' | {row["after_window_keys"]} | {usd(row["known_after_window"])} | {row["unknown_amounts"]} |')
    h_cross = next(row for row in summary["year_end"] if (row["year"], row["model"]) == ("2019", "H"))
    return f"""# Журнал дивидендных требований до погашения

Журнал принимает {summary["claim_keys"]} начисления на входящие количества девяти самостоятельных книг. Номинал заносится на дату возникновения права. На каждом закрытии из открытых прав выделяются достигшие планового срока, еще не наступившие и требования с неизвестной датой. Число начислений с известным номиналом равно {summary["known_amount_count"]}. По {summary["amount_unknown_count"]} записям сумма и срок остаются UNKNOWN. Из них {summary["unknown_target_amounts"]} относятся к текущей очереди, еще {summary["unknown_excluded_t_amounts"]} к случаю T 08.10.2020, поиск по которому закрыт. Журнал прошел {summary["dates"]} закрытий. Датированных записей погашения на входе нет, поэтому увеличение доступной кассы и NAV из журнала равно нулю. [Начисления модели](../../../shared/claims.csv)

## Право B от 13 февраля 2019 года

По выпуску 137 у B до торгов было 116 акций. Ставка 0,91 USD дает номинал {usd(base["2019-02-13"]["focus_amount"])} USD, плановый срок приходится на 01.03. На эту дату право становится наступившим по плану и остается открытым. На 04.03 оно по-прежнему входит в наступившие требования. Весь известный итог наступивших требований книги на обе даты составляет {usd(base["2019-03-01"]["known_due"])} USD

| Сценарий | Дата | Полный открытый номинал, USD | Известные наступившие, USD | Полные наступившие, USD | Известный номинал без срока, USD |
| --- | --- | ---: | ---: | ---: | ---: |
{chr(10).join(changes)}

При скрытии ставки номинал одного права становится UNKNOWN. До 01.03 заведомо более поздний срок оставляет итог наступивших прав определенным. С 01.03 в него входит неизвестное слагаемое. При скрытии только срока номинал остается {usd(base["2019-02-13"]["focus_amount"])} USD, а итог наступивших требований становится UNKNOWN с даты начисления. Подстановка была сделана только в двух тестовых копиях

## Неизвестное право и граница года

У H на 31.05.2019 в выпуске 274 было 15 акций. Без ставки и срока полный открытый итог и итог наступивших требований неизвестны. На дату события сохраняются известный открытый номинал {usd(h["known_open"])} USD, из него наступившие {usd(h["known_due"])} USD и еще не наступившие {usd(h["known_not_due"])} USD. Известные суммы сохраняются без списания по предполагаемому платежу

| Год | Книга | Известный открытый номинал, USD | Известные наступившие, USD | Прав со сроком вне окна | Их известный номинал, USD | Сумм UNKNOWN |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(year_rows)}

На последних датах {summary["after_window_keys"]} прав имеют срок вне окна. У {summary["sentinel_after_window_count"]} из них передан признак AFTER_WINDOW, у остальных известна дата в следующем году. Например, у H в книге 2019 осталось {usd(h_cross["known_after_window"])} USD по выпуску 390 с плановой датой 02.01.2020. На том же закрытии 31.12.2019 новая книга H за 2020 год открывается с нулевым регистром. Фактическое погашение права прежней книги остается UNKNOWN

Для следующего этапа подтвержденные условия принимаются после проверки связи события в resolve. Ставка с тем же ключом пересчитывает номинал на входящее количество, известный срок меняет дату плановой классификации. Для перевода в деньги нужна запись погашения по конкретному праву. Опубликованный журнал остается ведомостью требований, фактическая расходуемость денег UNKNOWN, новый торговый цикл STOP
"""


def write_result(repo, output):
    result, summary = calculate(repo / TASK / "shared")
    manifest = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    publication = dict(summary, base=BASE, input_manifest_sha256=manifest)
    output.mkdir(parents=True, exist_ok=True)
    for name, fields in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(result[name])
    (output / "summary.json").write_text(json.dumps(publication, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
