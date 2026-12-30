"""Журнал дивидендных требований до свидетельства о погашении."""

from collections import defaultdict
from datetime import date
from fractions import Fraction
from heapq import heappop, heappush


MISSING = (None, "", "UNKNOWN")
AFTER_WINDOW = "AFTER_WINDOW"
MODELS = ("H", "B", "M")
YEARS = ("2019", "2020", "2021")
FIELDS = ("year", "model", "date", "known_open", "open_total", "known_due", "due_total",
          "unknown_amounts", "unknown_dates")
TARGETS = {
    ("274", "2019-05-31"), ("274", "2019-11-27"), ("137", "2019-11-06"),
    ("107", "2019-06-14"), ("107", "2019-09-13"), ("107", "2019-12-13"),
    ("319", "2021-04-30"), ("319", "2021-05-28"), ("3", "2021-10-07"),
}


def read_field(row, name, source):
    try:
        return row[name]
    except KeyError as exc:
        raise ValueError(f"{source}: отсутствует поле {name}") from exc


def index(rows, columns, source):
    result = {}
    for row in rows:
        key = tuple(read_field(row, f, source) for f in columns)
        if key in result:
            raise ValueError(f"{source}: дубликат ключа {key}")
        result[key] = row
    return result


def iso_day(value, source):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError(f"{source}: недопустимая дата {value!r}")


def exact(value, source) -> Fraction | None:
    if value in MISSING:
        return None
    if type(value) not in (str, int, Fraction):
        raise ValueError(f"{source}: недопустимое число {value!r}")
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{source}: недопустимое число {value!r}") from exc
    if result < 0:
        raise ValueError(f"{source}: отрицательный номинал {value!r}")
    return result


def planned(value, source):
    if value in MISSING:
        return None
    return AFTER_WINDOW if value == AFTER_WINDOW else iso_day(value, source)


def cell(value):
    return "UNKNOWN" if value is None else str(value)


def claim_records(calendar, claims):
    dates = index(calendar, ("year", "model", "date"), "calendar")
    groups = defaultdict(list)
    for year, model, day in dates:
        if year not in YEARS or model not in MODELS:
            raise ValueError(f"calendar: неизвестная книга {(year, model)}")
        iso_day(day, "calendar")
        if not f"{int(year) - 1}-12-31" <= day <= f"{year}-12-31":
            raise ValueError(f"calendar: дата не относится к книге {(year, model, day)}")
        groups[year, model].append(day)

    arrivals = defaultdict(list)
    for key, row in index(claims, ("year", "model", "date", "issue"), "claims").items():
        year, model, day, issue = key
        source = f"claims {key}"
        if key[:3] not in dates:
            raise ValueError(f"{source}: дата вне переданного календаря")
        if not isinstance(issue, str) or not issue or issue in MISSING:
            raise ValueError(f"{source}: отсутствует номер выпуска")
        amount = exact(read_field(row, "amount", source), source)
        due = planned(read_field(row, "due", source), source)
        arrivals[year, model, day].append((issue, amount, due))
    return dates, groups, arrivals


def schedule_details(calendar, claims):
    dates, groups, arrivals = claim_records(calendar, claims)
    daily = {}
    for (year, model), days in groups.items():
        known_open = known_due = known_not_due = known_undated = Fraction(0)
        unknown_amounts = unknown_dates = unknown_due_amounts = unknown_future_amounts = unclear_maturity = 0
        queue = []
        for day in sorted(days):
            key = year, model, day
            for issue, amount, due in arrivals[key]:
                if amount is None:
                    unknown_amounts += 1
                else:
                    known_open += amount
                if due is None:
                    unknown_dates += 1
                    if amount != 0:
                        unclear_maturity += 1
                    if amount is not None:
                        known_undated += amount
                else:
                    if amount is None:
                        unknown_future_amounts += 1
                    else:
                        known_not_due += amount
                    if due != AFTER_WINDOW:
                        heappush(queue, (due, day, issue, amount))

            while queue and queue[0][0] <= day:
                _, _, _, amount = heappop(queue)
                if amount is None:
                    unknown_future_amounts -= 1
                    unknown_due_amounts += 1
                else:
                    known_not_due -= amount
                    known_due += amount
            due_total = None if unknown_due_amounts or unclear_maturity else known_due
            not_due_total = None if unknown_future_amounts or unclear_maturity else known_not_due
            daily[key] = dict(
                year=year, model=model, date=day, known_open=cell(known_open),
                open_total=cell(None if unknown_amounts else known_open),
                known_due=cell(known_due), due_total=cell(due_total),
                unknown_amounts=str(unknown_amounts), unknown_dates=str(unknown_dates),
                known_not_due=cell(known_not_due), not_due_total=cell(not_due_total),
                known_undated=cell(known_undated), available_for_purchases="0",
            )
    return [daily[key] for key in dates]


def schedule(calendar, claims):
    """По одному состоянию на дату календаря, все поля строковые."""
    return [{field: row[field] for field in FIELDS} for row in schedule_details(calendar, claims)]


def nominal(prior, rate, source):
    number = exact(prior, f"{source}/prior")
    if number is not None and number.denominator != 1:
        raise ValueError(f"{source}: количество должно быть целым")
    if number == 0:
        return Fraction(0)
    return number * rate if number is not None and rate is not None else None


def apply_resolved(claims, resolved):
    """Копия claims с условиями, уже проверенными resolve, для ретроспективного учета."""
    facts = index(resolved, ("issue", "date"), "resolved")
    original = index(claims, ("year", "model", "date", "issue"), "claims")
    result = []
    for key, row in original.items():
        current = dict(row)
        event_key = key[3], key[2]
        fact = facts.get(event_key)
        if event_key in TARGETS and fact is not None:
            match = read_field(fact, "match", "resolved")
            refs = read_field(fact, "refs", "resolved")
            if match not in ("UNKNOWN", "EX", "PAY"):
                raise ValueError(f"resolved: недопустимая связь {event_key}")
            confirmed_refs = (isinstance(refs, str) and all(
                ref.startswith(("sol_1-", "sol_3-", "sol_4-")) and len(ref) > 6 and not any(c.isspace() for c in ref)
                for ref in refs.split("|")
            ))
            if match in ("EX", "PAY") and confirmed_refs:
                new_rate = exact(read_field(fact, "rate", "resolved"), f"resolved {event_key}/rate")
                offered_due = read_field(fact, "due", "resolved")
                new_due = None if offered_due in MISSING else iso_day(offered_due, f"resolved {event_key}/due")
                changed = False
                if read_field(row, "rate", "claims") in MISSING and new_rate is not None:
                    new_amount = nominal(read_field(row, "prior", "claims"), new_rate, f"claims {key}")
                    old_amount = exact(read_field(row, "amount", "claims"), f"claims {key}/amount")
                    if old_amount is not None and new_amount is not None and old_amount != new_amount:
                        raise ValueError(f"resolved: номинал расходится с установленной суммой {event_key}")
                    current["rate"] = cell(new_rate)
                    if old_amount is None:
                        current["amount"] = cell(new_amount)
                    changed = True
                if read_field(row, "due", "claims") in MISSING and new_due is not None:
                    current["due"] = new_due
                    changed = True
                if changed:
                    current["corrected"] = "1"
        result.append(current)
    return result
