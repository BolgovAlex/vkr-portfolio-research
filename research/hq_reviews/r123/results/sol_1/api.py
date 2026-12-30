"""Сопоставление исторических объявлений и начисления по входящим акциям"""

import re
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from urllib.parse import urlsplit


UNKNOWN = "UNKNOWN"
SCOPE = "RETROSPECTIVE"
FINDING_FIELDS = (
    "issue", "date", "anchor", "issuer", "security_class", "unit", "match", "ex", "record", "rate", "due",
    "refs", "scope",
)
SOURCE_FIELDS = ("ref", "url", "document_date", "locator", "fact", "sha256")


def _day(value, source):
    if value in ("", UNKNOWN):
        return None
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{source}: ожидается дата ГГГГ-ММ-ДД") from error
    if day.isoformat() != value:
        raise ValueError(f"{source}: ожидается дата ГГГГ-ММ-ДД")
    return value


def _rate(value, source):
    if value in ("", UNKNOWN):
        return None
    if type(value) is not int and not isinstance(value, (str, Fraction)):
        raise ValueError(f"{source}: ожидается точная сумма")
    try:
        result = Fraction(value)
    except (TypeError, ValueError, ZeroDivisionError) as error:
        raise ValueError(f"{source}: ожидается точная сумма") from error
    if result < 0:
        raise ValueError(f"{source}: отрицательный дивиденд")
    return result


def _insert(index, key, row, source):
    if key in index:
        raise ValueError(f"{source}: повтор ключа {key}")
    index[key] = row


def _source_index(rows):
    result = {}
    for row in rows:
        ref = row["ref"]
        url = urlsplit(row["url"])
        if not ref.startswith("sol_1-") or url.scheme != "https" or not url.netloc or not row["locator"] or not row["fact"]:
            raise ValueError(f"sources: неполная привязка документа {ref}")
        if row["sha256"] != UNKNOWN and not re.fullmatch(r"[a-f0-9]{64}", row["sha256"]):
            raise ValueError(f"sources: неверная контрольная сумма {ref}")
        _insert(result, ref, _day(row["document_date"], "sources.document_date"), "sources")
    return result


def _base_cases(cases):
    result = {}
    for row in cases:
        key = row["issue"], _day(row["date"], "cases.date")
        if not key[0] or key[1] is None or row["assignment"] != "sol_1":
            raise ValueError(f"cases: недопустимый ключ {key}")
        _insert(result, key, row, "cases")
    return result


def _documented(candidates, row, source_dates):
    anchor = re.fullmatch(r"US\.CIK([0-9]{10})\.COMMON", row["anchor"])
    accepted = []
    for fact in candidates:
        if (anchor is None or fact["cik"] != anchor[1] or fact["symbol"] != row["symbol"]
                or not fact["issuer"] or fact["security_class"] != "COMMON" or fact["unit"] != "USD_PER_COMMON_THEN"):
            continue
        dates = [source_dates.get(fact[k]) for k in ("ref", "identity_ref")]
        if any(day is None or not "2018-01-01" <= day <= "2020-12-31" for day in dates):
            continue
        typed = {k: _day(fact[k], f"facts.{k}") for k in ("declared", "ex", "record", "due")}
        amount = _rate(fact["rate"], "facts.rate")
        if (typed["declared"] is not None
                and any(typed[k] is not None and typed["declared"] > typed[k] for k in ("record", "due"))):
            raise ValueError(f"facts: даты условий противоречат объявлению {fact['ref']}")
        accepted.append(dict(fact, **typed, rate=amount))
    return accepted


def _unique(rows, field):
    values = {row[field] for row in rows if row[field] is not None}
    if len(values) == 1:
        return next(iter(values)), False
    return None, len(values) > 1


def _finding(case, candidates, dates):
    confirmed = _documented(candidates, case, dates)
    issuer, issuer_conflict = _unique(confirmed, "issuer")
    result = {field: UNKNOWN for field in FINDING_FIELDS}
    result.update(issue=case["issue"], date=case["date"], anchor=case["anchor"], scope=SCOPE)
    if issuer is not None:
        result.update(issuer=issuer, security_class="COMMON", unit="USD_PER_COMMON_THEN")

    hint = None if case["pay_hint"] == "OUTSIDE" else _day(case["pay_hint"], "cases.pay_hint")
    direct = [fact for fact in confirmed if fact["ex"] == case["date"]]
    pay = [fact for fact in confirmed if fact["ex"] is None and hint is not None and fact["due"] == hint]
    linked = direct + pay
    contradicted_ex = any(fact["ex"] is not None and fact["ex"] != case["date"] and fact["due"] == hint
                          for fact in confirmed if hint is not None)
    if contradicted_ex:
        return result, "Документированная ex-дата расходится с модельным днем"
    if not linked:
        return result, "Нет подтвержденной связи по ex или точной подсказке срока"
    if issuer_conflict or any(_unique(linked, field)[1] for field in ("declared", "record")):
        return result, "Несовместимые признаки события"
    result["match"] = "EX" if direct else "PAY"
    result["refs"] = "|".join(sorted({fact["ref"] for fact in linked}))
    disputed = []
    for field in ("ex", "record", "rate", "due"):
        value, conflict = _unique(linked, field)
        if conflict:
            disputed.append(field)
        if value is not None:
            result[field] = str(value)
    reason = "Прямая биржевая дата" if direct else "Единственное объявление с точным днем pay_hint"
    if disputed:
        reason += ". Противоречие поля " + ", ".join(disputed)
    return result, reason


def build_findings(cases, facts, sources):
    """Вернуть три строки условий и отдельную ведомость связи с прежними датами"""
    cases_by_key = _base_cases(cases)
    dates = _source_index(sources)
    grouped, seen = defaultdict(list), {}
    for fact in facts:
        key = fact["issue"], fact["date"]
        if key not in cases_by_key:
            raise ValueError(f"facts: свидетельство для случая вне задания {key}")
        _insert(seen, (*key, fact["ref"]), fact, "facts")
        grouped[key].append(fact)

    pay_keys = Counter((case["anchor"], case["pay_hint"]) for case in cases_by_key.values())
    findings, links = [], []
    for key, case in cases_by_key.items():
        candidates = grouped[key]
        result, reason = _finding(case, candidates, dates)
        if result["match"] == "PAY" and pay_keys[case["anchor"], case["pay_hint"]] > 1:
            result.update(dict.fromkeys(("match", "ex", "record", "rate", "due", "refs"), UNKNOWN))
            reason = "На один плановый день приходится несколько модельных событий выпуска"
        findings.append(result)
        refs = set(result["refs"].split("|"))
        matched = [fact for fact in candidates if fact["ref"] in refs]
        identities = "|".join(sorted({fact["identity_ref"] for fact in matched})) or UNKNOWN
        links.append(dict(
            issue=key[0], date=key[1], anchor=case["anchor"], signal=case["signal"], pay_hint=case["pay_hint"],
            documented_due=result["due"], match=result["match"], issuer_refs=identities,
            condition_refs=result["refs"], reason=reason,
        ))
    return findings, links


def apply_rights(cases, positions, findings):
    """Рассчитать номинальные права по имеющимся лотам без движения денег"""
    cases_by_key = _base_cases(cases)
    by_case, seen = {}, {}
    for row in findings:
        key = row["issue"], row["date"]
        if key not in cases_by_key or row["anchor"] != cases_by_key[key]["anchor"]:
            raise ValueError(f"findings: чужой ключ или anchor {key}")
        _insert(by_case, key, row, "findings")
    result = []
    for row in positions:
        key = row["issue"], row["date"]
        source = f"positions {row['year']}/{row['model']}/{key}"
        if key not in cases_by_key or row["year"] != str(key[1])[:4] or row["model"] not in ("H", "B", "M"):
            raise ValueError(f"{source}: нет случая")
        try:
            if type(row["prior"]) is not int and not isinstance(row["prior"], str):
                raise ValueError
            prior = int(row["prior"])
        except (TypeError, ValueError) as error:
            raise ValueError(f"{source}: количество должно быть целым") from error
        if prior < 0:
            raise ValueError(f"{source}: отрицательное количество")
        _insert(seen, (row["year"], row["model"], *key), row, "positions")
        case, finding = cases_by_key[key], by_case.get(key)
        linked = finding is not None and (
            (finding["match"] == "EX" and finding["ex"] == case["date"])
            or (finding["match"] == "PAY" and finding["ex"] == UNKNOWN
                and finding["due"] == case["pay_hint"] and finding["due"] not in ("", UNKNOWN, "OUTSIDE"))
        )
        accepted = (linked and finding["refs"] != UNKNOWN
                    and finding["scope"] == SCOPE and finding["security_class"] == "COMMON"
                    and finding["unit"] == "USD_PER_COMMON_THEN")
        before = _rate(case["rate"], "cases.rate")
        before_due = _day(case["due"], "cases.due")
        after = before if before is not None or not accepted else _rate(finding["rate"], "findings.rate")
        after_due = before_due if before_due is not None or not accepted else _day(finding["due"], "findings.due")
        old_amount = prior * before if before is not None else (Fraction(0) if prior == 0 else None)
        new_amount = prior * after if after is not None else (Fraction(0) if prior == 0 else None)
        result.append(dict(
            year=row["year"], model=row["model"], issue=key[0], date=key[1], prior=prior,
            old_rate=before, rate=after, old_due=before_due, due=after_due, old_accrued=old_amount,
            known_accrued=new_amount if new_amount is not None else Fraction(0), accrued=new_amount,
            known_increment=(new_amount or 0) - (old_amount or 0),
            accrual_delta=new_amount - old_amount if new_amount is not None and old_amount is not None else None,
            open_at_plan_due=new_amount if after_due is not None else None,
            cash_credit=Fraction(0), actual_credit=UNKNOWN,
            match=finding["match"] if accepted else UNKNOWN, refs=finding["refs"] if accepted else UNKNOWN,
        ))
    return result
