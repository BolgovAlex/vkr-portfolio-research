"""Офлайн-передача документированных условий по DTE в R123."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

CYCLE = Path("research/hq_reviews/r123")
BASE = "75148d3f15b80cf04ebf7375c13c5d35356c67da"
UNKNOWN = "UNKNOWN"
ROLE = "sol_4"
YEAR_END = "2019-12-31"
ISSUER = "DTE Energy Company"
CLASS = "COMMON"
UNIT = "USD_PER_COMMON_THEN"
ANCHOR = "US.CIK0000936340.COMMON"
FINDING_FIELDS = (
    "issue", "date", "anchor", "issuer", "security_class", "unit", "match", "ex", "record", "rate", "due",
    "refs", "scope",
)
SOURCE_FIELDS = ("ref", "url", "document_date", "locator", "fact", "sha256")
CANDIDATE_FIELDS = (
    "issue", "date", "ref", "record", "rate", "due", "prior_b", "amount_if_linked_usd", "due_window", "reason",
)


def _read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def _day(raw, source):
    try:
        valid = date.fromisoformat(raw).isoformat() == raw
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError(f"{source}: недопустимая дата {raw}")
    return raw


def _rate(raw, source):
    if raw == UNKNOWN:
        return None
    try:
        rate = Fraction(raw)
    except (ValueError, ZeroDivisionError, TypeError) as exc:
        raise ValueError(f"{source}: недопустимая ставка {raw}") from exc
    if rate <= 0:
        raise ValueError(f"{source}: недопустимая ставка {raw}")
    return rate


def _index(rows, fields, source):
    index = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in index:
            raise ValueError(f"{source}: повторный ключ {key}")
        index[key] = row
    return index


def _match(case, fact):
    if fact["ex"] != UNKNOWN:
        return "EX" if fact["ex"] == case["date"] else UNKNOWN
    hint = case["pay_hint"]
    return "PAY" if hint not in (UNKNOWN, "OUTSIDE") and fact["due"] == hint else UNKNOWN


def _agreed(values):
    known = list(dict.fromkeys(val for val in values if val is not None and val != UNKNOWN))
    return (known[0] if len(known) == 1 else UNKNOWN), len(known) > 1


def findings(cases, facts, sources):
    """Применять только прямо связанные документированные поля."""
    seen_sources = _index(sources, ("ref",), "sources")
    for (ref,), source in seen_sources.items():
        published = _day(source["document_date"], "sources.document_date")
        if not ref.startswith(ROLE + "-") or not "2018-01-01" <= published <= "2020-12-31":
            raise ValueError(f"sources: источник вне описи или окна {ref}")
    case_keys = _index(cases, ("issue", "date"), "cases")
    facts_by_case = defaultdict(list)
    for (issue, day, ref), fact in _index(facts, ("issue", "date", "ref"), "facts").items():
        case = case_keys.get((issue, day))
        if case is None or fact["anchor"] != case["anchor"] or (ref,) not in seen_sources:
            raise ValueError(f"facts: чужой ключ, anchor или источник {(issue, day, ref)}")
        if (fact["issuer"], fact["security_class"], fact["unit"]) != (ISSUER, CLASS, UNIT):
            raise ValueError(f"facts: неподтвержденный класс или единица {(issue, day, ref)}")
        for field in ("ex", "record", "due"):
            if fact[field] != UNKNOWN:
                _day(fact[field], f"facts.{field}")
        _rate(fact["rate"], "facts.rate")
        facts_by_case[issue, day].append(fact)

    observations = []
    rejected = []
    reasons = {}
    for (issue, day), case in case_keys.items():
        _day(day, "cases.date")
        if (issue, case["symbol"], case["anchor"], case["assignment"]) != ("107", "DTE", ANCHOR, ROLE):
            raise ValueError(f"cases: чужой выпуск, anchor или роль {(issue, day)}")
        hint = case["pay_hint"]
        if hint not in (UNKNOWN, "OUTSIDE"):
            _day(hint, "cases.pay_hint")
        docs = facts_by_case[issue, day]
        links = [(fact, _match(case, fact)) for fact in docs]
        conflicting_ex = any(fact["ex"] not in (UNKNOWN, day) and fact["due"] == hint
                             for fact in docs if hint not in (UNKNOWN, "OUTSIDE"))
        matched = [(fact, label) for fact, label in links if label != UNKNOWN and not conflicting_ex]
        labels = {label for _, label in matched}
        match = "EX" if "EX" in labels else "PAY" if "PAY" in labels else UNKNOWN
        eligible = [fact for fact, _ in matched]
        record, record_conflict = _agreed(fact["record"] for fact in eligible)
        rate, rate_conflict = _agreed(_rate(fact["rate"], "facts.rate") for fact in eligible)
        due, due_conflict = _agreed(fact["due"] for fact in eligible)
        if conflicting_ex:
            reason = "CONFLICTING_EX"
        elif record_conflict or rate_conflict or due_conflict:
            reason = "FIELD_CONFLICT"
        elif match != UNKNOWN:
            reason = "DOCUMENTED_" + match
        elif docs:
            reason = "OUTSIDE_WITHOUT_EX" if hint == "OUTSIDE" else "EVENT_LINK_UNKNOWN"
        else:
            reason = "NO_DATED_EVENT_DOCUMENT"
        reasons[issue, day] = reason
        for fact, _ in links:
            if fact not in eligible:
                rejected.append((fact, reason))
        observations.append({
            "issue": issue, "date": day, "anchor": case["anchor"], "issuer": ISSUER,
            "security_class": CLASS, "unit": UNIT, "match": match,
            "ex": day if match == "EX" else UNKNOWN, "record": record, "rate": rate, "due": due,
            "refs": "|".join(fact["ref"] for fact in eligible) if eligible else UNKNOWN,
            "scope": "RETROSPECTIVE",
        })
    return observations, rejected, reasons


def _nominal(qty, rate):
    if qty == 0:
        return Fraction(0)
    return None if rate is None else qty * rate


def apply(cases, admitted, positions, reasons):
    """Сохранить неизвестную полную сумму при неполном наборе условий."""
    keys = ("issue", "date")
    raw_cases = _index(cases, keys, "cases")
    accepted = _index(admitted, keys, "findings")
    result = []
    for (year, model, issue, day), row in _index(positions, ("year", "model", "issue", "date"), "positions").items():
        key = issue, day
        if key not in raw_cases or key not in accepted:
            raise ValueError(f"positions: чужой ключ {key}")
        case, linked = raw_cases[key], accepted[key]
        try:
            qty = int(row["prior"])
        except ValueError as exc:
            raise ValueError(f"positions.prior: недопустимое количество {key}") from exc
        if qty < 0:
            raise ValueError(f"positions.prior: отрицательное количество {key}")
        old_rate = _rate(case["rate"], "cases.rate")
        new_rate = old_rate if old_rate is not None else _rate(linked["rate"], "findings.rate")
        old_due = case["due"]
        new_due = old_due if old_due != UNKNOWN else linked["due"]
        old_amount, amount = _nominal(qty, old_rate), _nominal(qty, new_rate)
        result.append({
            "year": year, "model": model, "issue": issue, "date": day, "prior": qty, "match": linked["match"],
            "before_rate": old_rate, "after_rate": new_rate, "before_due": old_due, "after_due": new_due,
            "before_amount_usd": old_amount, "after_amount_usd": amount,
            "change_usd": amount - old_amount if amount is not None and old_amount is not None else None,
            "newly_known_usd": amount if old_amount is None and amount is not None else Fraction(0),
            "payment_evidence": UNKNOWN, "reason": reasons[key],
        })
    return result


def checkpoints(claims):
    """Номинальная очередь до проверки факта погашения."""
    result = []
    for claim in claims:
        due = claim["after_due"]
        days = {claim["date"], YEAR_END}
        if due != UNKNOWN and due <= YEAR_END:
            days.add(due)
        for day in sorted(days):
            nominal = claim["after_amount_usd"]
            if due == UNKNOWN:
                status = "UNKNOWN_DUE"
                due_amount = None if nominal != 0 else Fraction(0)
            elif due > YEAR_END:
                status, due_amount = "AFTER_WINDOW", Fraction(0)
            elif day < due:
                status, due_amount = "PLANNED", Fraction(0)
            else:
                status, due_amount = "DUE_UNCONFIRMED", nominal
            result.append({
                **{field: claim[field] for field in ("year", "model", "issue", "date")},
                "asof": day, "planned_due": due, "nominal_claim_usd": nominal, "nominal_due_usd": due_amount,
                "status": status, "credited_usd": Fraction(0), "payment_evidence": UNKNOWN,
            })
    return result


def candidates(rejected, claims):
    amounts = {(r["issue"], r["date"]): r["prior"] for r in claims if r["year"] == "2019" and r["model"] == "B"}
    result = []
    for fact, reason in rejected:
        issue, day, due = (fact[field] for field in ("issue", "date", "due"))
        qty = amounts[issue, day]
        result.append({
            "issue": issue, "date": day, "ref": fact["ref"], "record": fact["record"], "rate": fact["rate"],
            "due": due, "prior_b": qty, "amount_if_linked_usd": _nominal(qty, _rate(fact["rate"], "facts.rate")),
            "due_window": UNKNOWN if due == UNKNOWN else "AFTER_WINDOW" if due > YEAR_END else "IN_WINDOW",
            "reason": reason,
        })
    return result


def _serial(obj):
    if obj is None:
        return UNKNOWN
    if isinstance(obj, Fraction):
        return str(obj)
    if isinstance(obj, dict):
        return {key: _serial(val) for key, val in obj.items()}
    if isinstance(obj, list):
        return [_serial(val) for val in obj]
    return obj


def _csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(_serial(rows))


def _display(value, places):
    if value is None or value == UNKNOWN:
        return UNKNOWN
    exact = Fraction(value)
    return format(Decimal(exact.numerator) / Decimal(exact.denominator), f".{places}f").replace(".", ",")


def section(summary):
    table = []
    for row in summary["claims"]:
        table.append(
            f"| {row['date']} | {row['prior']} | {row['match']} | {_display(row['after_rate'], 4)} "
            f"| {row['after_due']} | {_display(row['before_amount_usd'], 3)} | {_display(row['after_amount_usd'], 3)} |"
        )
    june = summary["claims"][0]
    dec = summary["candidates"][0]
    comparison = dec["amount_if_linked_usd"] - dec["prior_b"] * june["after_rate"]
    return "\n".join([
        "# Как уточнение условий DTE меняет известные права B",
        "",
        "В книге B старта 2019 рассмотрены три входящих остатка обыкновенных акций DTE Energy Company. "
        "Сумма права равна остатку до торгов, умноженному на ставку в исторической единице. Условия применены ретроспективно",
        "",
        "| Дата модели | Акции до торгов | Связь | Ставка, USD | Плановая выплата | Сумма до, USD | Сумма после, USD |",
        "| --- | ---: | --- | ---: | --- | ---: | ---: |",
        *table,
        "",
        f"На {june['date']} документ от 9 мая указывает фиксацию 17 июня и срок {june['after_due']}. "
        f"Этот срок совпадает с точным днем прежней записи. Связь PAY дает {june['prior']} × "
        f"{_display(june['after_rate'], 4)} = {_display(june['after_amount_usd'], 3)} USD известного номинала. "
        "Биржевая ex-дата осталась UNKNOWN. На 15 июля в ведомости возникает номинал с наступившим сроком и без "
        "свидетельства о погашении. Фактическое поступление и доступность денег остаются UNKNOWN. "
        "[Объявление DTE от 9 мая](https://www.prnewswire.com/news-releases/dte-energy-issues-dividend-300847464.html)",
        "",
        "Для 13 сентября в очереди есть точный день 15 октября. В пределах разрешенного поиска не найдено "
        "первичного документа, который связывает ставку этого начисления с 15 октября или прямо указывает ex 13 сентября",
        "",
        f"Документ от 28 октября дает декабрьского кандидата со ставкой {_display(dec['rate'], 4)} USD, "
        f"датой фиксации {dec['record']} и плановой выплатой {dec['due']}. Для 79 акций это "
        f"{_display(dec['amount_if_linked_usd'], 4)} USD при подтверждении связи, на {_display(comparison, 4)} USD "
        "выше расчета по прежней ставке. OUTSIDE в старой записи не содержит дня платежа. Отдельной явной связи "
        "с ex 13 декабря нет. Поэтому кандидат остается вне проводок B. Его срок находится за закрытием книги 2019, "
        "в новый старт 2020 ведомость не переносится. "
        "[Сообщение эмитента в приложении к 8-K](https://www.sec.gov/Archives/edgar/data/936340/000093634019000254/exhibit991-9302019.htm)",
        "",
        f"Итог по трем начислениям остается UNKNOWN, определенная часть "
        f"{_display(summary['known_amount_after_usd'], 3)} USD. Контрольная ведомость не увеличивает кассу "
        "или наблюдаемые денежные компоненты R70. Новый прогон STOP",
        "",
        "[Вход программы](findings.csv), [ведомость](claim_calendar.csv), [кандидат](candidates.csv), [источники](sources.csv)",
    ]) + "\n"


def run(root, out):
    shared = root / CYCLE / "shared"
    evidence = Path(__file__).resolve().parent / "evidence"
    cases, positions = (_read(shared / name) for name in ("sol_4.csv", "sol_4_positions.csv"))
    facts, sources = (_read(evidence / name) for name in ("facts.csv", "sources.csv"))
    admitted, rejected, reasons = findings(cases, facts, sources)
    claims = apply(cases, admitted, positions, reasons)
    calendar = checkpoints(claims)
    isolated = candidates(rejected, claims)
    after = [row["after_amount_usd"] for row in claims]
    known = sum((amount for amount in after if amount is not None), Fraction(0))
    summary = {
        "base_sha": BASE, "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "scope": "RETROSPECTIVE", "matching_rows": sum(row["match"] != UNKNOWN for row in admitted),
        "unknown_amounts": after.count(None), "known_amount_after_usd": known,
        "total_amount_after_usd": None if None in after else known, "claims": claims, "candidates": isolated,
        "paid_actual": UNKNOWN, "cash_added_usd": Fraction(0), "market_run": "STOP",
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, fields, rows in (
        ("findings", FINDING_FIELDS, admitted), ("sources", SOURCE_FIELDS, sources),
        ("position_claims", tuple(claims[0]), claims), ("claim_calendar", tuple(calendar[0]), calendar),
        ("candidates", CANDIDATE_FIELDS, isolated),
    ):
        _csv(out / f"{name}.csv", fields, rows)
    (out / "summary.json").write_text(json.dumps(_serial(summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
