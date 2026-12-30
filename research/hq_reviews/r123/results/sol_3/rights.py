"""Привязка датированных объявлений к входящим остаткам R123"""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction


UNKNOWN = "UNKNOWN"
ROLE = "sol_3"
COMMON = "COMMON"
UNIT = "USD_PER_COMMON_THEN"
FINDING_FIELDS = (
    "issue", "date", "anchor", "issuer", "security_class", "unit", "match", "ex",
    "record", "rate", "due", "refs", "scope",
)
SOURCE_FIELDS = ("ref", "url", "document_date", "locator", "fact", "sha256")


def day(value, label):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{label}: INVALID_ISO_DATE {value!r}")


def rate_value(value, label):
    if value == UNKNOWN:
        return None
    try:
        parsed = Fraction(value) if isinstance(value, str) else None
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"{label}: INVALID_RATE {value!r}") from error
    if parsed is None or parsed < 0:
        raise ValueError(f"{label}: INVALID_RATE {value!r}")
    return parsed


def encoded(value):
    return UNKNOWN if value is None else str(value)


def key(row):
    issue, when = row["issue"], row["date"]
    if not isinstance(issue, str) or not issue.isascii() or not issue.isdecimal():
        raise ValueError(f"INVALID_ISSUE {issue!r}")
    return issue, day(when, f"issue {issue}")


def indexed(rows, key_fn, label):
    result = {}
    for row in rows:
        k = key_fn(row)
        if k in result:
            raise ValueError(f"{label}: DUPLICATE_KEY {k}")
        result[k] = row
    return result


def unique(values):
    known = {value for value in values if value != UNKNOWN}
    return next(iter(known)) if len(known) == 1 else UNKNOWN


def common_terms(documents):
    seen = indexed(documents, lambda doc: doc["ref"], "sources")
    candidates = defaultdict(list)
    for ref, doc in seen.items():
        when = day(doc["document_date"], ref)
        if not ref.startswith(f"{ROLE}-") or not "2021-01-01" <= when <= "2021-12-31":
            raise ValueError(f"sources: OUT_OF_SCOPE {ref}/{when}")
        for term in doc["terms"]:
            if term["security_class"] != COMMON or term["unit"] != UNIT:
                continue
            for field in ("ex", "record", "due"):
                if term[field] != UNKNOWN:
                    day(term[field], f"{ref}/{field}")
            rate = rate_value(term["rate"], f"{ref}/rate")
            candidates[doc["anchor"], doc["symbol"]].append((doc, term, rate))
    return candidates


def findings(cases, documents):
    """Фиксирует EX по объявлению и PAY по точной единственной подсказке"""
    case_index = indexed(cases, key, "cases")
    pay_hints = Counter((row["anchor"], row["pay_hint"]) for row in cases)
    evidence = common_terms(documents)
    result = []
    for (issue, when), case in case_index.items():
        if case["assignment"] != ROLE or not "2021-01-01" <= when <= "2021-12-31":
            raise ValueError(f"cases: OUT_OF_SCOPE {(issue, when)}")
        anchor, hint = case["anchor"], case["pay_hint"]
        candidates = evidence[anchor, case["symbol"]]
        direct = [item for item in candidates if item[1]["ex"] == when]
        pay = [item for item in candidates
               if item[1]["due"] == hint and hint not in (UNKNOWN, "OUTSIDE", "")]
        match, selected = UNKNOWN, []
        if direct:
            match, selected = "EX", direct
        elif len(pay) == 1 and pay[0][1]["ex"] == UNKNOWN and pay_hints[anchor, hint] == 1:
            match, selected = "PAY", pay
        issuer = unique(doc["issuer"] for doc, _, _ in candidates)
        if issuer == UNKNOWN:
            match, selected = UNKNOWN, []
        result.append(dict(
            issue=issue, date=when, anchor=anchor, issuer=issuer,
            security_class=COMMON if issuer != UNKNOWN else UNKNOWN,
            unit=UNIT if issuer != UNKNOWN else UNKNOWN, match=match,
            ex=when if match == "EX" else UNKNOWN,
            record=unique(term["record"] for _, term, _ in selected),
            rate=unique(encoded(rate) for _, _, rate in selected),
            due=unique(term["due"] for _, term, _ in selected),
            refs="|".join(sorted({doc["ref"] for doc, _, _ in selected})) or UNKNOWN,
            scope="RETROSPECTIVE",
        ))
    return result


def claims(cases, positions, changes):
    """Разделяет прирост известной части, изменение полного права и проводку"""
    case_index = indexed(cases, key, "cases")
    findings_index = indexed(changes, key, "findings")
    if case_index.keys() != findings_index.keys():
        raise ValueError("findings: CASE_KEYS_MISMATCH")
    position_index = indexed(positions, lambda row: (row["year"], row["model"], *key(row)), "positions")
    rows = []
    for (year, model, issue, when), row in sorted(position_index.items()):
        k = (issue, when)
        if k not in case_index or year != when[:4] or model not in ("H", "B", "M"):
            raise ValueError(f"positions: UNMATCHED_KEY {(year, model, issue, when)}")
        raw_q = row["prior"]
        if not isinstance(raw_q, str) or not raw_q.isascii() or not raw_q.isdecimal() or int(raw_q) <= 0:
            raise ValueError(f"positions: INVALID_PRIOR {(year, model, issue, when)} {raw_q!r}")
        prior = int(raw_q)
        case, new = case_index[k], findings_index[k]
        if new["anchor"] != case["anchor"]:
            raise ValueError(f"findings: ANCHOR_MISMATCH {k}")
        old_rate = rate_value(case["rate"], f"cases {k}")
        old_due = case["due"]
        supported = new["match"] in ("EX", "PAY")
        rate = old_rate
        if rate is None and supported:
            rate = rate_value(new["rate"], f"findings {k}")
        due = new["due"] if old_due == UNKNOWN and supported else old_due
        old = prior * old_rate if old_rate is not None else None
        amount = prior * rate if rate is not None else None
        before_known, after_known = old or Fraction(0), amount or Fraction(0)
        rows.append(dict(
            year=year, model=model, issue=issue, date=when, prior=prior,
            old_rate=encoded(old_rate), old_due=old_due, old_amount_usd=encoded(old),
            old_known_usd=encoded(before_known), rate=encoded(rate), due=due,
            amount_usd=encoded(amount), known_usd=encoded(after_known),
            known_gain_usd=encoded(after_known - before_known),
            full_change_usd=encoded(amount - old if amount is not None and old is not None else None),
            match=new["match"], refs=new["refs"], actual_receipt=UNKNOWN,
            spendable=UNKNOWN, cash_credit_usd="0",
        ))
    return rows


def entitlement_calendar(rows):
    """Календарь одного требования до и на плановый день, без зачисления"""
    calendar = []
    for row in rows:
        base = {field: row[field] for field in ("year", "model", "issue", "due", "amount_usd", "known_usd")}
        base.update(origin=row["date"], actual_receipt=UNKNOWN, spendable=UNKNOWN, cash_credit_usd="0")
        due = row["due"]
        status = due
        if due not in (UNKNOWN, "AFTER_WINDOW"):
            status = "DUE_PLAN_ONLY" if due <= row["date"] else "FUTURE_PLAN"
        calendar.append(dict(base, as_of=row["date"], checkpoint="ORIGIN", term_status=status))
        if status == "FUTURE_PLAN" and due[:4] == row["year"]:
            calendar.append(dict(base, as_of=due, checkpoint="PLANNED_DATE", term_status="DUE_PLAN_ONLY"))
    return sorted(calendar, key=lambda row: (
        row["year"], row["model"], row["as_of"], row["origin"], row["issue"],
    ))


def compare_two_events(rows, issue):
    """Применяет старую ставку к изменению количества, затем меняет ставку"""
    by_book = defaultdict(list)
    for row in rows:
        if row["issue"] == issue:
            by_book[row["year"], row["model"]].append(row)
    result = []
    for (year, model), items in sorted(by_book.items()):
        if len(items) != 2:
            continue
        first, second = sorted(items, key=lambda row: row["date"])
        q1, q2 = first["prior"], second["prior"]
        r1 = rate_value(first["rate"], f"claims {issue}/{first['date']}")
        r2 = rate_value(second["rate"], f"claims {issue}/{second['date']}")
        quantity_effect = (q2 - q1) * r1 if r1 is not None else None
        rate_effect = q2 * (r2 - r1) if r1 is not None and r2 is not None else None
        total = quantity_effect + rate_effect if rate_effect is not None else None
        result.append(dict(
            year=year, model=model, issue=issue, first_date=first["date"], second_date=second["date"],
            first_prior=q1, second_prior=q2, first_rate=first["rate"], second_rate=second["rate"],
            first_right_usd=first["amount_usd"], second_right_usd=second["amount_usd"],
            quantity_effect_usd=encoded(quantity_effect),
            rate_effect_usd=encoded(rate_effect), total_change_usd=encoded(total),
        ))
    return result
