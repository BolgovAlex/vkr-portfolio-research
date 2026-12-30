"""Дневной регистр дивидендных прав на закрепленных остатках."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


MICRO = 1_000_000
UNKNOWN = (None, "", "UNKNOWN")
CASE_IDS = {("157", "2020-02-06"): "FE|2020-02-06", ("3", "2020-10-08"): "T|2020-10-08"}
TERMS = ("rate_usd", "due_date")
DIVIDEND_FIELDS = {*TERMS, "record_date", "ex_primary", "issuer_paid_date"}


def iso_day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Некорректная дата: {value!r}")
    return value


def exact(value) -> Fraction | None:
    if value in UNKNOWN:
        return None
    if type(value) not in (str, int, Fraction):
        raise ValueError(f"Недопустимый тип числа: {type(value).__name__}")
    try:
        number = Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"Некорректная сумма: {value!r}") from exc
    if number < 0:
        raise ValueError(f"Отрицательная величина: {value!r}")
    return number


def scheduled(value):
    return None if value in UNKNOWN else iso_day(value)


def quantity(value) -> int | None:
    number = exact(value)
    if number is None:
        return None
    if number.denominator != 1:
        raise ValueError(f"Дробное количество: {value!r}")
    return number.numerator


def index_patches(patches):
    selected, seen = {}, set()
    for row in patches:
        field, case = row["field"], row["case_id"]
        if field not in DIVIDEND_FIELDS and case not in CASE_IDS.values():
            continue
        if case not in CASE_IDS.values() or field not in DIVIDEND_FIELDS:
            raise ValueError(f"Неизвестный ключ поправки к дивиденду: {(case, field)}")
        key = case, field
        if key in seen:
            raise ValueError(f"Дубликат поправки: {key}")
        seen.add(key)
        status = row["status"]
        if status not in ("DOCUMENTED", "UNKNOWN", "CONFLICT"):
            raise ValueError(f"Недопустимый статус поправки: {key}")
        if row["scope"] not in ("RETROSPECTIVE", "KNOWN_BY_SIGNAL"):
            raise ValueError(f"Недопустимая область поправки: {key}")
        if status == "DOCUMENTED":
            if row["new"] in UNKNOWN or row["evidence_id"] in UNKNOWN:
                raise ValueError(f"Нет значения или подтверждения поправки: {key}")
        elif row["new"] != "UNKNOWN":
            raise ValueError(f"Значение без доказательства: {key}")
        if field in TERMS:
            selected[key] = row
    return selected


def patched_term(value, case, field, patches, parse):
    row = patches.get((case, field))
    if row is None:
        return value, "SOURCE" if value is not None else "UNKNOWN", ""
    if row["status"] != "DOCUMENTED":
        return value, row["status"], row["evidence_id"]
    if parse(row["old"]) != value:
        raise ValueError(f"Прежнее значение поправки расходится с источником: {(case, field)}")
    return parse(row["new"]), "DOCUMENTED", row["evidence_id"]


@dataclass
class Right:
    model: str
    issue: str
    origin: str
    prior: int | None
    case_id: str
    source_rate: Fraction | None
    source_due: str | None
    rate: Fraction | None
    due: str | None
    amount: Fraction | None
    rate_status: str
    due_status: str
    rate_evidence: str
    due_evidence: str
    settlement_date: str | None = None
    observed_paid: Fraction | None = None
    posted: Fraction | None = Fraction(0)
    available_date: str | None = None
    resolution: str = "OPEN"

    def record(self, last_day):
        if self.resolution == "OPEN":
            if self.amount == 0:
                status = "ZERO_RECORDED"
            elif self.amount is None:
                status = "OPEN_UNKNOWN_AMOUNT"
            elif self.due is None or self.due <= last_day:
                status = "AWAITING_SETTLEMENT"
            else:
                status = "DUE_AFTER_WINDOW"
        else:
            status = self.resolution
        remaining = Fraction(0) if status == "SETTLED" else self.amount
        return dict(
            model=self.model, issue=self.issue, origin=self.origin, case_id=self.case_id,
            prior=self.prior, source_rate=self.source_rate, source_due=self.source_due,
            rate=self.rate, due=self.due, rate_status=self.rate_status, due_status=self.due_status,
            rate_evidence=self.rate_evidence, due_evidence=self.due_evidence,
            accrued_micro=self.amount, settlement_date=self.settlement_date, observed_paid_micro=self.observed_paid,
            posted_micro=self.posted, remaining_micro=remaining,
            available_date="" if self.amount == 0 else self.available_date, status=status,
        )


def accrue(row, patches):
    model, issue, origin = row["model"], row["issue"], row["origin"]
    before = quantity(row["prior"])
    case = CASE_IDS.get((issue, origin), "")
    source_rate = exact(row["source_rate_usd_per_share"])
    source_due = scheduled(row["source_due"])
    rate, rate_status, rate_evidence = patched_term(source_rate, case, "rate_usd", patches, exact)
    due, due_status, due_evidence = patched_term(source_due, case, "due_date", patches, scheduled)
    amount = None
    if before == 0:
        amount = Fraction(0)
    elif before is not None and rate is not None:
        amount = before * rate * MICRO
    return Right(model, issue, origin, before, case, source_rate, source_due, rate, due, amount,
                 rate_status, due_status, rate_evidence, due_evidence)


def settle(right, row, next_day):
    if right.settlement_date is not None:
        raise ValueError(f"Повторное погашение: {(right.model, right.issue, right.origin)}")
    right.settlement_date = row["date"]
    observed = exact(row["amount_micro"])
    right.observed_paid = observed
    if right.amount is None or observed is None:
        right.posted = None
        if observed is None:
            right.resolution = "UNKNOWN_SETTLEMENT_AMOUNT"
        elif right.prior is None:
            right.resolution = "UNVERIFIED_QUANTITY"
        else:
            right.resolution = "UNVERIFIED_RATE"
        return None
    if observed != right.amount:
        raise ValueError(f"Погашение расходится с номиналом: {(right.model, right.issue, right.origin)}")
    right.posted = observed
    right.resolution = "SETTLED"
    if observed:
        right.available_date = next_day
    return observed


def group_by_session(rows, field, sessions):
    grouped = defaultdict(list)
    for row in rows:
        day = iso_day(row[field])
        key = row["model"], day
        if key not in sessions:
            raise ValueError(f"Запись вне календаря книги: {key}")
        grouped[key].append(row)
    return grouped


def ledger_with_audit(accruals, settlements, calendar, patches):
    sessions = set()
    calendars = defaultdict(list)
    for row in calendar:
        key = row["model"], iso_day(row["date"])
        if key in sessions:
            raise ValueError(f"Дубликат календаря: {key}")
        sessions.add(key)
        calendars[key[0]].append(key[1])
    earned_on = group_by_session(accruals, "origin", sessions)
    paid_on = group_by_session(settlements, "date", sessions)
    corrections = index_patches(patches)

    days_out, right_keys, confirmed_days = [], [], []
    for model, days in sorted(calendars.items()):
        days.sort()
        next_day = dict(zip(days, days[1:]))
        rights = {}
        known_open = known_available = Fraction(0)
        unknown_open = 0
        available_unproved = False
        for day in days:
            key = model, day
            known_earned = known_paid = Fraction(0)
            earned_unproved = paid_unproved = False
            for row in earned_on[key]:
                right = accrue(row, corrections)
                right_key = right.issue, right.origin
                if right_key in rights:
                    raise ValueError(f"Двойное начисление: {(model, *right_key)}")
                rights[right_key] = right
                if right.amount is None:
                    unknown_open += 1
                    earned_unproved = True
                else:
                    known_open += right.amount
                    known_earned += right.amount
            for row in paid_on[key]:
                right_key = row["issue"], iso_day(row["origin"])
                right = rights.get(right_key)
                if right is None:
                    raise ValueError(f"Погашение без ранее возникшего права: {(model, *right_key)}")
                amount = settle(right, row, next_day.get(day))
                if amount is None:
                    paid_unproved = True
                else:
                    known_open -= amount
                    known_paid += amount
            days_out.append(dict(
                model=model, date=day, earned_micro=None if earned_unproved else known_earned,
                paid_micro=None if paid_unproved else known_paid, rights_micro=None if unknown_open else known_open,
                available_from_prior_micro=None if available_unproved else known_available, unknown_open=unknown_open,
            ))
            confirmed_days.append(dict(
                model=model, date=day, known_paid_micro=known_paid, known_rights_micro=known_open,
                known_available_from_prior_micro=known_available,
            ))
            known_available += known_paid
            available_unproved |= paid_unproved

        right_keys.extend(rights[key].record(days[-1]) for key in sorted(rights))
    return days_out, right_keys, confirmed_days


def ledger(accruals, settlements, calendar, patches):
    """Начисления, погашения и перенос прав в порядке model,date."""
    try:
        return ledger_with_audit(accruals, settlements, calendar, patches)[0]
    except KeyError as exc:
        raise ValueError(f"Нет обязательного поля: {exc.args[0]}") from exc
