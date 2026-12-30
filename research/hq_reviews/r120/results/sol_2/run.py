"""Офлайн-повтор учета R120 Sol 2."""

import argparse
from collections import Counter
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import MICRO, ledger_with_audit
from study import (
    CANDIDATE, MONEY_FIELDS, NO_SETTLEMENTS, NO_SETTLEMENTS_CANDIDATE, SOURCE, compare_reference,
    daily_rows, prefix_checks, right_rows, single_event, strict_fe_result, with_t_candidate,
)


TASK = Path("research/hq_reviews/r120")
BASE = "9a3d163790ccc64867dcaa8fc1494f3c75e6b302"
DAILY = "model date earned_micro paid_micro rights_micro available_from_prior_micro unknown_open"
FIELDS = {
    "r68_daily": f"mode {DAILY} known_paid_micro known_rights_micro known_available_from_prior_micro",
    "r68_keys": (
        "mode model issue origin case_id prior source_rate source_due rate due rate_status due_status rate_evidence "
        "due_evidence accrued_micro settlement_date observed_paid_micro posted_micro remaining_micro available_date status"
    ),
    "r68_reconciliation": (
        "mode model date " + " ".join(f"expected_{field} {field} {field}_status" for field in MONEY_FIELDS)
    ),
    "strict_fe": f"{DAILY} issue origin planned_date original_status quantity_at_origin settlement_evidence right_status",
    "event_effect": (
        "model issue origin symbol prior source_rate source_due effective_rate effective_due terms_status admission ex_scope "
        "source_accrued_micro candidate_accrued_micro observed_payment_date observed_paid_micro source_posted_micro "
        "candidate_posted_micro source_status candidate_status source_available_date candidate_available_date "
        "remaining_without_settlement_micro"
    ),
    "prefix_checks": "mode model through dates withheld_payments status",
}


def read(repo, dataset):
    with (repo / TASK / "shared" / f"{dataset}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def calendar_only(repo):
    with (repo / TASK / "shared/reference.csv").open(encoding="utf-8", newline="") as stream:
        return [{name: row[name] for name in ("model", "date")} for row in csv.DictReader(stream)]


def calculate(repo):
    needs = read(repo, "needs")
    accruals = read(repo, "accruals")
    candidate_accruals, candidate = with_t_candidate(accruals, read(repo, "candidate"), needs)
    calendar = calendar_only(repo)
    strict = strict_fe_result(read(repo, "strict_fe"), needs)

    # В этих двух расчетах файл погашений еще не открыт
    without = ledger_with_audit(accruals, [], calendar, [])
    without_candidate = ledger_with_audit(candidate_accruals, [], calendar, [])
    settlements = read(repo, "settlements")
    ledgers = {
        SOURCE: ledger_with_audit(accruals, settlements, calendar, []),
        CANDIDATE: ledger_with_audit(candidate_accruals, settlements, calendar, []),
        NO_SETTLEMENTS: without,
        NO_SETTLEMENTS_CANDIDATE: without_candidate,
    }
    prefix = prefix_checks({SOURCE: accruals, CANDIDATE: candidate_accruals}, settlements, calendar, ledgers)
    checked = compare_reference(read(repo, "reference"), ledgers)

    result = dict(r68_daily=daily_rows(ledgers), r68_keys=right_rows(ledgers, candidate),
                  r68_reconciliation=checked, strict_fe=strict, prefix_checks=prefix,
                  event_effect=single_event(ledgers, candidate, "FE") + single_event(ledgers, candidate, "T"))
    summary = summarize(result, candidate, len(accruals), len(settlements), len(calendar))
    return result, summary


def summarize(result, candidate, accruals, settlements, dates):
    counts = {}
    for mode in (SOURCE, CANDIDATE):
        values = [row for row in result["r68_reconciliation"] if row["mode"] == mode]
        rights = [row for row in result["r68_keys"] if row["mode"] == mode]
        counts[mode] = dict(
            statuses_by_field={field: dict(Counter(row[f"{field}_status"] for row in values)) for field in MONEY_FIELDS},
            statuses_by_right=dict(Counter(row["status"] for row in rights)),
            settled_without_observed_next_session=sum(
                row["status"] == "SETTLED" and row["posted_micro"] > 0 and row["available_date"] is None
                for row in rights if row["posted_micro"] is not None
            ),
        )
    closed = {}
    for mode in (SOURCE, CANDIDATE, NO_SETTLEMENTS, NO_SETTLEMENTS_CANDIDATE):
        closed[mode] = [row for row in result["r68_daily"] if row["mode"] == mode and row["date"] == "2020-12-30"]
    return dict(
        base=BASE, input_counts=dict(accruals=accruals, observed_settlements=settlements, calendar_dates=dates),
        comparison=counts, end_of_window=closed, events=result["event_effect"],
        strict_fe=result["strict_fe"], prefix_pass=sum(row["status"] == "MATCH" for row in result["prefix_checks"]),
        candidate=dict(issue=candidate["issue"], status=candidate["status"], admission=candidate["admission"],
                       ex_scope=candidate["ex_scope"], terms_status=candidate["terms_status"],
                       identity_status=candidate["identity_status"], scheduled_pay_qualifier=candidate["scheduled_pay_qualifier"]),
        restrictions=dict(original_R43="STOP", T_rate_and_due_documented="UNKNOWN",
                          strict_FE_holder_settlement="UNKNOWN", actual_cash_availability="UNKNOWN", market_run="STOP"),
    )


def usd(micro):
    if micro is None:
        return "UNKNOWN"
    value = Fraction(micro)
    if value.denominator != 1:
        return str(value / MICRO)
    dollars, part = divmod(abs(value.numerator), MICRO)
    decimal = f"{part:06d}".rstrip("0").ljust(2, "0")
    sign = "-" if value < 0 else ""
    return f"{sign}{dollars},{decimal}"


def section(summary):
    events = summary["events"]
    strict = {row["model"]: row for row in summary["strict_fe"] if row["date"] == "2020-03-02"}
    fe_rows, t_rows = [], []
    for model in ("H", "B", "M"):
        fe = next(row for row in events if row["model"] == model and row["symbol"] == "FE")
        fe_rows.append(f'| {model} | {usd(strict[model]["rights_micro"])} | {usd(strict[model]["available_from_prior_micro"])}'
                       f' | {usd(fe["source_posted_micro"])} | {fe["source_available_date"] or "Денежного переноса нет"} |')
        t = next(row for row in events if row["model"] == model and row["symbol"] == "T")
        t_rows.append(f'| {model} | {t["prior"]} | {usd(t["candidate_accrued_micro"])}'
                      f' | {t["source_status"]} | {t["candidate_available_date"]} |')
    initial = summary["comparison"][SOURCE]
    conditional = summary["comparison"][CANDIDATE]
    verified = initial["statuses_by_right"]["SETTLED"]
    all_pays = conditional["statuses_by_right"]["SETTLED"]
    equal = sum(row.get("MATCH", 0) for row in conditional["statuses_by_field"].values())
    missing_reference = sum(row.get("REFERENCE_UNKNOWN", 0) for row in conditional["statuses_by_field"].values())
    settled_at_end = conditional["settled_without_observed_next_session"]
    unchanged = {row["model"]: row for row in summary["end_of_window"][NO_SETTLEMENTS_CANDIDATE]}
    return f"""# Перенос дивидендного требования через неторговый день

Право записывается по выпуску, дате возникновения и книге. Его номинал в USD равен количеству акций до торгов, умноженному на ставку в историческом номинале. Нулевое количество дает отдельную запись с суммой ноль. Позднейшее уменьшение количества акций не списывает ранее возникшее право. Плановый срок служит ориентиром для проверки. Из требований в погашения сумма переходит однократно при точном совпадении с датированной записью модели. На открытии сессии доступны только погашения предшествующих сессий

## FE в двух отдельных учетных версиях

Право FE возникло 06.02.2020 при ставке 0,39 USD на акцию. Плановый срок 01.03.2020 пришелся на воскресенье. В новом переходе для строгого среза R43 право осталось в счете 02.03 и 03.03, а доступная сумма из этого права осталась нулевой до подтверждения погашения. Исторический статус STOP остается в строгом срезе. В R68 сохраненная запись погашения от 02.03 прошла сверку и дала доступность положительных сумм с 03.03. [Строгий срез R43](../../../shared/strict_fe.csv), [записи погашения R68](../../../shared/settlements.csv)

| Книга | Номинал FE в R43 на обе даты, USD | Доступно из FE в R43, USD | Погашено в модели R68 на 02.03, USD | Первое открытие с доступной суммой в R68 |
| --- | ---: | ---: | ---: | --- |
{chr(10).join(fe_rows)}

## Три ключа T в R68

Без поправок сверились {verified} из {summary["input_counts"]["observed_settlements"]} записей погашения. Для T от 08.10 отсутствуют исходные ставка и срок. Три записи от 02.11 сохранены как UNVERIFIED_RATE. Их суммы не использовались для восстановления ставки. В день записи неизвестен общий итог погашений, со следующей сессии неизвестен полный накопленный итог погашений. Подтвержденные части доступны для отдельной сверки. Открытые права T остаются в требованиях с неизвестным номиналом

В отдельной копии входа гипотеза 0,52 USD на историческую акцию и срок 02.11.2020 воспроизвела {all_pays} погашений. На {summary["input_counts"]["calendar_dates"]} датах совпали все {equal} числовые контрольные суммы. У {missing_reference} ячеек начальной даты контрольная сумма не задана. У {settled_at_end} положительных погашений в последнюю сессию дата следующего открытия в описи отсутствует. [Условный кандидат, другая площадка](../../../shared/candidate.csv), [контрольные суммы](../../../shared/reference.csv)

| Книга | Акций до торгов 08.10 | Условный номинал T, USD | Статус погашения в исходном расчете | Доступность из T в условной модели |
| --- | ---: | ---: | --- | --- |
{chr(10).join(t_rows)}

При расчете без файла погашений доступная сумма из этого регистра равна нулю во всех трех книгах. Даже при принятии условных условий T номинал всех открытых требований на 30.12 составляет {usd(unchanged["H"]["rights_micro"])} USD в H, {usd(unchanged["B"]["rights_micro"])} USD в B и {usd(unchanged["M"]["rights_micro"])} USD в M. Дневной результат сохранился во всех {summary["prefix_pass"]} проверках с физическим удалением записей после даты среза

Для документальной поправки T остается получить датированное подтверждение эмитента или SEC о ставке в базе тогдашних обыкновенных акций и объявленном сроке. Привязка к ex основной площадки и дата доступности денег держателю остаются отдельными фактами. Для FE в строгом срезе требуется датированная запись зачисления или выписка по соответствующему счету с привязкой к праву. Фактическое зачисление и расходуемость остаются UNKNOWN
"""


def write_result(repo, output):
    result, summary = calculate(repo)
    summary["input_manifest_sha256"] = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    for name, fields in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()}
                             for row in result[name])
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True,
                                                    default=str) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
