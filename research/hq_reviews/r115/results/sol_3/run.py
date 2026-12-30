"""Реестр условных денег и дат по подготовленным условиям R115."""

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import file_digest
import json
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import claims, has_special, rate

INPUT_REVISION = "26d2e8be7272e1c9227458281e79719c875ef794"
PREFIX = Path("research/hq_reviews/r115")
MANIFEST_HASH = "2ec7f69ae46da88183c8daa464b1625ccd867e3656516729ac9677e3c19b6bb3"
TERM_FIELDS = (
    "event_id", "series", "issue", "effective", "kind", "branch", "source_line", "signal", "gap", "cash",
    "successor", "ratio", "special", "record", "announced_payment", "note",
)
IDENTITY_FIELDS = ("event_id", "series", "issue", "effective", "kind", "branch", "source_line")
SERIES = ("GAP", "TERMS")
LAST = date(2021, 12, 31)
UNKNOWN = "UNKNOWN"
CMX = "GAP|CMX-200703|2007-03-22|CONVERSION"
UNOCAL = "TERMS|CUSIP.915289102|2005-08-10|CONVERSION"
SEARS = "TERMS|CUSIP.812387108|2005-03-24|CONVERSION"
PROVIDIAN = "TERMS|CUSIP.74406A102|2005-10-01|CONVERSION"
MBNA = "TERMS|CUSIP.55262L100|2006-01-01|CONVERSION"
REEBOK = "TERMS|CUSIP.758110100|2006-01-31|CONVERSION"
IMNX = "GAP|IMNX-200207|2002-07-15|CONVERSION"
SCOPE = {
    "data": "R115_PREPARED_TERMS",
    "branch_scope": "CONDITIONAL",
    "account_eligibility": UNKNOWN,
    "actual_credit": UNKNOWN,
    "cash_availability": UNKNOWN,
    "market_run": "STOP",
    "market_years_completed": 0,
}


class InputMissing(ValueError):
    """Нет целой строки или файла из описи."""


def require(condition, label, reason):
    if not condition:
        raise ValueError(f"{label} - {reason}")


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    require(sha256(manifest) == MANIFEST_HASH, "sol_3.sha256", "хеш описи изменился")
    declared = {name: digest for digest, name in (
        line.split() for line in manifest.read_text(encoding="utf-8").splitlines()
    )}
    inputs = {}
    for name in ("sol_3-paths.txt", "shared/terms.csv"):
        relative = PREFIX / name
        digest = sha256(repo / relative)
        require(digest == declared[str(relative)], name, "хеш входа изменился")
        inputs[name] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": inputs}


def date_field(row, name):
    value = row[name]
    if value == "":
        return None
    try:
        result = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"неверная дата {name}") from error
    require(result.isoformat() == value and result <= LAST, row["event_id"], f"дата {name} вне формата или окна")
    return result


def unique_terms(rows):
    seen = set()
    for row in rows:
        require(set(row) == set(TERM_FIELDS) and all(type(value) is str for value in row.values()),
                "terms.csv", "неверная схема строки")
        event_id, series, issue = (row[name] for name in ("event_id", "series", "issue"))
        kind, branch = row["kind"], row["branch"]
        require(series in SERIES and kind in ("CONVERSION", "VENUE") and bool(issue) and bool(branch),
                "terms.csv", "неверная принадлежность строки")
        require(event_id == "|".join((series, issue, row["effective"], kind)), event_id, "не сходится ключ события")
        key = event_id, branch
        require(key not in seen, key, "повтор или конфликт ветви")
        seen.add(key)
        require(date_field(row, "effective") is not None, event_id, "нет даты действия")
        for field in ("signal", "gap", "record", "announced_payment"):
            date_field(row, field)
        source_line = row["source_line"]
        require(source_line.isascii() and source_line.isdecimal() and int(source_line) > 1,
                key, "неверный номер строки источника")
        ratio = rate(row, "ratio")
        require(ratio is None or ratio == 0 or bool(row["successor"]), key, "нет выпуска преемника")
        unit = claims(row, 1, 1)
        if kind == "VENUE":
            require(unit["exchange_cash"] is None and ratio is None, key, "условия обмена в записи площадки")
        yield row, ratio, unit


def fractional_component(row, ratio):
    if ratio is None:
        return None, None, "UNKNOWN_RATIO"
    fractional = ratio % 1
    if not fractional:
        return fractional, 0, "NO_FRACTION_FOR_ONE_OLD_SHARE"
    note = row["note"]
    if row["event_id"] == UNOCAL and "Fractional share receives cash" in note:
        return fractional, None, "CASH_PROMISED_AMOUNT_UNKNOWN"
    return fractional, None, "FRACTION_CASH_TERMS_UNKNOWN"


def exchange_status(unit):
    if unit is None:
        return UNKNOWN
    return "EXPLICIT_ZERO_RATE" if unit == 0 else "KNOWN_RATE"


def special_status(row, unit, unknown_quantity):
    if not has_special(row):
        return "NO_SEPARATE_EVENT_IN_TERMS"
    if unit is None:
        return "RATE_UNKNOWN"
    if unknown_quantity is not None:
        return "EXPLICIT_ZERO_RATE"
    if not row["record"]:
        return "RECORD_DATE_AND_QUANTITY_UNKNOWN"
    return "RECORD_QUANTITY_UNKNOWN"


def claim_row(row, ratio, unit):
    unknown_quantity = claims(row, None, None)
    fractional, fraction_cash, fraction_status = fractional_component(row, ratio)
    event_id = row["event_id"]
    may_have_fraction = row["kind"] == "CONVERSION" and (fractional is None or fractional > 0)
    return {
        **{name: row[name] for name in IDENTITY_FIELDS},
        "exchange_cash_per_old_usd": unit["exchange_cash"],
        "exchange_terms_status": exchange_status(unit["exchange_cash"]),
        "exchange_cash_with_unknown_quantity_usd": unknown_quantity["exchange_cash"],
        "exchange_claim_key": f"{event_id}/EXCHANGE_CASH" if row["kind"] == "CONVERSION" else None,
        "record": row["record"] or None,
        "special_cash_per_record_share_usd": unit["special_cash"],
        "special_cash_with_unknown_record_quantity_usd": unknown_quantity["special_cash"],
        "special_account_status": special_status(row, unit["special_cash"], unknown_quantity["special_cash"]),
        "special_claim_key": f"{event_id}/SPECIAL_CASH" if has_special(row) else None,
        "successor": row["successor"] or None, "successor_shares_per_old": ratio,
        "fraction_shares_per_unit": fractional, "fraction_cash_for_unit_usd": fraction_cash,
        "fraction_status": fraction_status,
        "fraction_claim_key": f"{event_id}/FRACTION_CASH" if may_have_fraction else None,
        "free_delta_usd": unit["free_delta"],
        "account_eligibility": UNKNOWN, "actual_credit": UNKNOWN, "cash_availability": UNKNOWN,
    }


def notice(row):
    """Отмечает только явные датированные свидетельства в заметках описи."""
    note = row["note"]
    event, branch = row["event_id"], row["branch"]
    if event == IMNX and "Объявление от 16 июля" in note:
        return date(2002, 7, 16), "ANNOUNCEMENT_DATE_REPORTED"
    if event == SEARS and branch == "no_valid_election" and "published on March 30" in note:
        return date(2005, 3, 30), "ALLOCATION_PUBLICATION_REPORTED"
    return None, UNKNOWN


def calendar_days(start, end):
    return (end - start).days if start is not None and end is not None else None


def timeline_row(row):
    signal, effective, record, payment = (date_field(row, name) for name in (
        "signal", "effective", "record", "announced_payment",
    ))
    published, publication_status = notice(row)
    if row["kind"] == "VENUE":
        right_status = "EXCHANGE_RIGHT_UNESTABLISHED"
    elif has_special(row):
        right_status = "CONDITIONAL_EXCHANGE_AND_SEPARATE_RECORD"
    else:
        right_status = "CONDITIONAL_EXCHANGE"
    return {
        **{name: row[name] for name in IDENTITY_FIELDS},
        "signal": signal, "gap": date_field(row, "gap"), "record": record,
        "signal_to_effective_days": calendar_days(signal, effective),
        "record_to_effective_days": calendar_days(record, effective),
        "reported_announcement_or_publication": published, "publication_status": publication_status,
        "effective_to_publication_days": calendar_days(effective, published),
        "participant_availability_of_terms": UNKNOWN,
        "announced_payment": payment,
        "announced_payment_status": "EXPECTED_DATE_REPORTED" if payment is not None else UNKNOWN,
        "effective_to_announced_payment_days": calendar_days(effective, payment),
        "right_status": right_status, "account_eligibility": UNKNOWN,
        "actual_credit_status": UNKNOWN, "actual_credit_date": None,
        "cash_availability_status": UNKNOWN, "spendable_from": None,
        "same_day_order_status": UNKNOWN if signal == effective else "SEPARATE_CALENDAR_DATES" if signal else "NO_SIGNAL_IN_TERMS",
    }


def series_summary(claim_rows, timeline):
    summaries = {}
    for series in SERIES:
        rows = [row for row in claim_rows if row["series"] == series]
        calendar = [row for row in timeline if row["series"] == series]
        terms = Counter(row["exchange_terms_status"] for row in rows)
        fraction = Counter(row["fraction_status"] for row in rows)
        summaries[series] = {
            "events": len({row["event_id"] for row in rows}), "branches": len(rows),
            "conversion_branches": sum(row["kind"] == "CONVERSION" for row in rows),
            "venue_branches": sum(row["kind"] == "VENUE" for row in rows),
            "branch_exchange_rate_status": dict(sorted(terms.items())),
            "known_exchange_rates": terms["KNOWN_RATE"] + terms["EXPLICIT_ZERO_RATE"],
            "separate_special_branches": sum(row["special_claim_key"] is not None for row in rows),
            "fraction_status_for_one_old_share": dict(sorted(fraction.items())),
            "announced_payment_dates": sum(row["announced_payment"] is not None for row in calendar),
            "actual_credit": UNKNOWN, "cash_availability": UNKNOWN,
        }
    return summaries


def analyze(rows):
    claim_rows, timeline = [], []
    for row, ratio, unit in unique_terms(rows):
        claim_rows.append(claim_row(row, ratio, unit))
        timeline.append(timeline_row(row))
    if not claim_rows:
        raise InputMissing("terms.csv - нет строк условий")
    cases = {
        event: [row for row in timeline if row["event_id"] == event]
        for event in (CMX, UNOCAL, SEARS, PROVIDIAN, MBNA, REEBOK)
    }
    for event, rows_at_event in cases.items():
        if not rows_at_event:
            raise InputMissing(f"terms.csv - отсутствует контрольное событие {event}")
    return claim_rows, timeline, cases


def summarize(claim_rows, timeline, cases, inputs):
    cash = {(row["event_id"], row["branch"]): row for row in claim_rows}
    cmx = cash[CMX, "ordinary"]
    return {
        "status": "OK", "scope": SCOPE, "runtime": "CPython 3.13", "inputs": inputs,
        "units": {
            "cash": "USD",
            "exchange_quantity": "old_shares_at_effective_boundary",
            "record_quantity": "old_shares_at_separate_record_boundary",
            "payment_lag": "calendar_days",
        },
        "series": series_summary(claim_rows, timeline),
        "cmx": {
            "event_id": CMX, "exchange_effective": cmx["effective"], "record": cmx["record"],
            "exchange_cash_per_old_usd": cmx["exchange_cash_per_old_usd"],
            "special_cash_per_record_share_usd": cmx["special_cash_per_record_share_usd"],
            "successor_shares_per_old": cmx["successor_shares_per_old"],
            "separate_dividend_amount_if_record_quantity_unknown": cmx["special_cash_with_unknown_record_quantity_usd"],
            "per_share_overstatement_or_understatement_usd": cmx["special_cash_per_record_share_usd"],
            "exchange_claim_key": cmx["exchange_claim_key"], "special_claim_key": cmx["special_claim_key"],
            "free_delta_usd": cmx["free_delta_usd"], "actual_credit": UNKNOWN,
        },
        "unocal": [
            {
                "branch": row["branch"], "effective": row["effective"],
                "announced_payment": row["announced_payment"],
                "effective_to_announced_payment_days": row["effective_to_announced_payment_days"],
                "exchange_cash_per_old_usd": cash[UNOCAL, row["branch"]]["exchange_cash_per_old_usd"],
                "successor_shares_per_old": cash[UNOCAL, row["branch"]]["successor_shares_per_old"],
                "fraction_status": cash[UNOCAL, row["branch"]]["fraction_status"],
                "actual_credit_status": row["actual_credit_status"], "cash_availability_status": row["cash_availability_status"],
            }
            for row in cases[UNOCAL]
        ],
        "date_cases": {event: cases[event] for event in (SEARS, PROVIDIAN, MBNA, REEBOK)},
    }


def display_rate(value, places=None):
    if value is None:
        return UNKNOWN
    number = Fraction(value)
    decimal = Decimal(number.numerator) / Decimal(number.denominator)
    if Fraction(decimal) != number:
        return str(number)
    text = format(decimal, "f" if places is None else f".{places}f")
    if Fraction(text) != number:
        text = format(decimal, "f")
    return text.replace(".", ",")


def unocal_lines(rows):
    names = {
        "default_or_mixed": "По умолчанию или смешанный",
        "valid_cash_election": "Выбор денег",
        "valid_stock_election": "Выбор акций",
    }
    fraction = {
        "CASH_PROMISED_AMOUNT_UNKNOWN": "Предусмотрен, сумма UNKNOWN",
        "FRACTION_CASH_TERMS_UNKNOWN": "Условия UNKNOWN",
    }
    for row in rows:
        day = row["announced_payment"]
        lag = row["effective_to_announced_payment_days"]
        yield (
            f"| {names[row['branch']]} | {display_rate(row['exchange_cash_per_old_usd'])} | "
            f"{display_rate(row['successor_shares_per_old'])} | {day or UNKNOWN} | "
            f"{lag if lag is not None else UNKNOWN} | {fraction[row['fraction_status']]} |"
        )


def build_section(summary):
    gap, terms = (summary["series"][series] for series in SERIES)
    cmx = summary["cmx"]
    special = display_rate(cmx["special_cash_per_record_share_usd"], 2)
    ratio = display_rate(cmx["successor_shares_per_old"])
    unocal = "\n".join(unocal_lines(summary["unocal"]))
    sears, providian, mbna, reebok = (summary["date_cases"][event][0]
                                      for event in (SEARS, PROVIDIAN, MBNA, REEBOK))
    return rf"""## Денежные права на разных границах события

В серии GAP известна денежная ставка обмена у {gap['known_exchange_rates']} из {gap['conversion_branches']} конверсий, включая явный ноль в {gap['branch_exchange_rate_status']['EXPLICIT_ZERO_RATE']} случаях. Еще у {gap['venue_branches']} записей о площадке или приостановке условия обмена UNKNOWN. В отдельной серии TERMS ставка обмена известна у {terms['known_exchange_rates']} из {terms['branches']} ветвей по {terms['events']} событиям. Условные суммы выражены в USD на одну старую акцию соответствующей границы. Ветви одного события сохраняются как альтернативы, каждая серия имеет собственные ключи [Денежные компоненты](claims.csv)

Деньги по обмену рассчитываются из ставки cash и количества на границе конверсии. Специальный дивиденд рассчитывается по собственной ставке и количеству на границе record. Для выкупа дроби сначала определяется дробная часть $q r - \lfloor q r \rfloor$, где $q$ - целое исходное количество и $r$ - коэффициент обмена. При положительной дроби сумму выкупа можно установить по отдельным условиям, статус суммы в выданных ветвях UNKNOWN. Ноль по основной денежной части и возможное требование по дроби сохраняются раздельно [Денежные компоненты](claims.csv)

### CMX

На закрытие {cmx['record']} ставка отдельного дивиденда равна {special} USD. Обмен {cmx['exchange_effective']} дает {ratio} CVS на старую акцию, денежная ставка самой конверсии UNKNOWN. Пусть $q_r$ - количество на закрытие даты record, $q_e$ - количество на границе обмена, $d$ - ставка спецдивиденда. Правильное дивидендное требование равно $d q_r$ USD. Подстановка $q_e$ дает ошибку $d(q_e-q_r)$ USD. При $q_e>q_r$ возникает завышение, при $q_e<q_r$ требование занижается, вплоть до нуля при $q_e=0$. Каждая лишняя или пропущенная акция меняет сумму на {special} USD

Реестр связывает спецдивиденд и денежную часть обмена с двумя компонентами одного события. Для счета однократная запись идентифицируется по счету, событию и компоненту. При повторе или конфликте ветви выдача реестра останавливается. Сумма {special} USD входит только в компонент специального дивиденда и сохраняется как ставка даже при неизвестном количестве на record [Реестр ключей и сумм](claims.csv)

### Unocal

Дата действия сделки {summary['unocal'][0]['effective']}. В двух ветвях объявленный срок отстоит от даты действия на 7 календарных дней. В ветви выбора акций денежная часть обмена равна явному нулю, срок отсутствует в условиях. У возможного выкупа дроби своя сумма и дата расчета, обе UNKNOWN

| Ветвь | USD обмена на старую акцию | Акции CVX на старую | Объявленный срок | Дней от действия | Выкуп дроби |
| --- | ---: | ---: | --- | ---: | --- |
{unocal}

### Когда одной даты недостаточно

| Случай | Даты из условий | Что теряется при свертывании |
| --- | --- | --- |
| Sears | Сигнал {sears['signal']}, обмен {sears['effective']}, публикация итогов распределения {sears['reported_announcement_or_publication']} | Публикация пришлась на {sears['effective_to_publication_days']} календарных дней позже обмена. У двух денежных ветвей установлено 50 USD на старую акцию. Для выбора акций в заметке указаны около 62,95% акций по 0,5 SHLD и около 37,05% по 50 USD. Индивидуальная аллокация UNKNOWN |
| Providian | Сигнал {providian['signal']}, действие {providian['effective']} | Сигнальный остаток и остаток на границе права требуют сверки. Установлено 2 USD и 0,4005 WM на старую акцию. Для обычного дивиденда и дроби нужны отдельные сведения |
| MBNA | Сигнал {mbna['signal']}, действие {mbna['effective']} | Сигнал и конверсия приходятся на разные календарные годы. Ставка 4,125 USD и 0,5009 BAC условна для прежнего владельца. Сведения о реинвестировании относятся к отдельному плану 401(k) |
| Reebok | Сигнал и действие {reebok['effective']} | Совпадение даты оставляет порядок относительно закрытия UNKNOWN. Из условий известно 59 USD на старую акцию, время возникновения права относительно сигнала и зачисление требуют подтверждения |

Учет различает дату объявления или публикации, договорную границу права, фактическое зачисление и расходуемость. Последние два статуса по выданным условиям остаются UNKNOWN. Вклад обработки условий в доступную кассу равен нулю. Фактический перевод и исходный баланс остаются неизвестными. Для следующего шага нужны остаток и выбор владельца на соответствующих границах, ставка и порядок выкупа дроби при ее наличии, затем подтвержденные расчет, проводка и доступный остаток счета [Раздельные даты и статусы](timeline.csv)
"""


def disk(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: disk(item) for key, item in value.items()}
    if isinstance(value, list):
        return [disk(item) for item in value]
    return value


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(disk, rows))


def write_json(path, value):
    path.write_text(json.dumps(disk(value), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        inputs = verify_inputs(args.repo)
        with (args.repo / PREFIX / "shared/terms.csv").open(newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            require(reader.fieldnames == list(TERM_FIELDS), "terms.csv", "неверный заголовок")
            claim_rows, timeline, examples = analyze(reader)
        summary = summarize(claim_rows, timeline, examples, inputs)
        section = build_section(summary)
    except (OSError, ValueError, csv.Error) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, InputMissing)) else "STOP"
        if isinstance(error, OSError):
            reason = "вход недоступен" if status == "UNKNOWN" else "ошибка чтения входа"
        else:
            reason = str(error)
        write_json(args.output / "summary.json", {
            "status": status, "reason": reason, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        (args.output / "section.md").write_text(f"{status} - {reason}\n", encoding="utf-8")
        print(f"{status} - {reason}", file=sys.stderr)
        return 2
    write_csv(args.output / "claims.csv", claim_rows)
    write_csv(args.output / "timeline.csv", timeline)
    (args.output / "section.md").write_text(section, encoding="utf-8")
    write_json(args.output / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
