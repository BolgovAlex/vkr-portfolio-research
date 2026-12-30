"""Авторское применение журнала R123 к подготовленным проекциям."""

from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from fractions import Fraction

from api import AFTER_WINDOW, TARGETS, cell, exact, index, planned, schedule, schedule_details


REFERENCE = ("2019", "B", "2019-02-13", "137")
UNCONFIRMED = ("2019", "H", "2019-05-31", "274")
REFERENCE_DATES = ("2019-02-13", "2019-02-28", "2019-03-01", "2019-03-04")
BOOK_KEY = ("year", "model", "date")
CLAIM_KEY = (*BOOK_KEY, "issue")


def read(shared, name):
    with (shared / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def day_key(row):
    return row["year"], row["model"], row["date"]


def stage(due, asof, last):
    if due is None:
        return "DATE_UNKNOWN"
    if due == AFTER_WINDOW or due > last:
        return "AFTER_WINDOW"
    return "DUE_UNCONFIRMED" if due <= asof else "NOT_DUE"


def key_states(calendar, claims):
    by_book = defaultdict(list)
    for row in calendar:
        by_book[row["year"], row["model"]].append(row["date"])
    timelines = {key: sorted(days) for key, days in by_book.items()}
    keys = index(claims, CLAIM_KEY, "claims")
    result = []
    for key, row in sorted(keys.items()):
        year, model, opened, issue = key
        days = timelines[year, model]
        due = planned(row["due"], f"claims {key}")
        amount = exact(row["amount"], f"claims {key}")
        first_due = ""
        if due is None:
            first_due = "UNKNOWN"
        elif due != AFTER_WINDOW:
            at = bisect_left(days, max(opened, due))
            if at < len(days):
                first_due = days[at]
        result.append(dict(
            year=year, model=model, date=opened, issue=issue, prior=row["prior"], rate=row["rate"],
            amount=cell(amount), due=cell(due), corrected=row["corrected"],
            stage_at_accrual=stage(due, opened, days[-1]), first_due_close=first_due, last_close=days[-1],
            stage_at_last_close=stage(due, days[-1], days[-1]), remaining_nominal=cell(amount),
            archive_target="True" if (issue, opened) in TARGETS else "False",
            settlement_evidence="UNKNOWN", available_for_purchases="0",
        ))
    return result


def control_sensitivity(calendar, claims):
    original = index(claims, CLAIM_KEY, "claims")[REFERENCE]
    if (original["prior"], exact(original["rate"], "reference rate"), original["due"]) != (
            "116", Fraction(91, 100), "2019-03-01"):
        raise ValueError("claims: изменились поля принятого контрольного события B")
    book = [row for row in calendar if (row["year"], row["model"]) == REFERENCE[:2]]
    base = [row for row in claims if (row["year"], row["model"]) == REFERENCE[:2]]
    cases = []
    for scenario in ("BASE", "RATE_HIDDEN", "DUE_HIDDEN"):
        records = []
        for source in base:
            row = dict(source)
            if (row["date"], row["issue"]) == REFERENCE[2:]:
                if scenario == "RATE_HIDDEN":
                    row.update(rate="UNKNOWN", amount="UNKNOWN")
                if scenario == "DUE_HIDDEN":
                    row["due"] = "UNKNOWN"
            records.append(row)
        key_state = next(row for row in key_states(book, records) if (row["date"], row["issue"]) == REFERENCE[2:])
        due = planned(key_state["due"], "reference due")
        for day in schedule_details(book, records):
            if day["date"] in REFERENCE_DATES:
                cases.append(dict(
                    scenario=scenario, **day, focus_issue=REFERENCE[3], origin=REFERENCE[2], focus_rate=key_state["rate"],
                    focus_amount=key_state["amount"], focus_due=key_state["due"],
                    focus_stage=stage(due, day["date"], key_state["last_close"]),
                ))
    return cases


def year_boundaries(daily, keys):
    books = defaultdict(list)
    for row in daily:
        books[row["year"], row["model"]].append(row)
    result = []
    for (year, model), days in sorted(books.items()):
        last = max(days, key=lambda row: row["date"])
        carried = [row for row in keys if (row["year"], row["model"], row["stage_at_last_close"]) ==
                   (year, model, "AFTER_WINDOW")]
        known = sum((Fraction(row["amount"]) for row in carried if row["amount"] != "UNKNOWN"), Fraction(0))
        result.append(dict(last, after_window_keys=str(len(carried)), known_after_window=cell(known),
                           after_window_total=cell(known) if all(row["amount"] != "UNKNOWN" for row in carried) else "UNKNOWN"))
    return result


def prefix_checks(calendar, claims, full):
    example_books = (
        ("2019", "B", "2019-02-28"),
        ("2019", "B", "2019-03-01"),
        ("2019", "H", "2019-05-31"),
        ("2020", "H", "2020-12-30"),
        ("2021", "M", "2021-12-09"),
    )
    result = []
    for year, model, through in example_books:
        key = year, model
        source_dates = [row for row in calendar if (row["year"], row["model"]) == key and row["date"] <= through]
        source_claims = [row for row in claims if (row["year"], row["model"]) == key and row["date"] <= through]
        observed = schedule(source_dates, source_claims)
        expected = [row for row in full if (row["year"], row["model"]) == key and row["date"] <= through]
        withheld = sum((row["year"], row["model"]) == key and row["date"] > through for row in claims)
        result.append(dict(year=year, model=model, through=through, dates=len(observed), withheld_claims=withheld,
                           status="MATCH" if observed == expected else "MISMATCH"))
    return result


def calculate(shared):
    calendar, claims = read(shared, "calendar"), read(shared, "claims")
    daily = schedule_details(calendar, claims)
    keys = key_states(calendar, claims)
    dates = {day_key(row): row for row in daily}
    boundaries = year_boundaries(daily, keys)
    out_window = [row for row in keys if row["stage_at_last_close"] == "AFTER_WINDOW"]
    sensitivity = control_sensitivity(calendar, claims)
    prefixes = prefix_checks(calendar, claims, schedule(calendar, claims))
    h_case = [dates["2019", "H", day] for day in ("2019-05-30", "2019-05-31", "2019-06-07", "2019-12-31")]
    targets = [row for row in keys if row["archive_target"] == "True"]
    summary = dict(
        dates=len(daily), books=len(boundaries), claim_keys=len(keys),
        known_amount_count=sum(row["amount"] != "UNKNOWN" for row in keys),
        amount_unknown_count=sum(row["amount"] == "UNKNOWN" for row in keys),
        due_unknown_count=sum(row["due"] == "UNKNOWN" for row in keys),
        after_window_keys=len(out_window),
        sentinel_after_window_count=sum(row["due"] == AFTER_WINDOW for row in out_window),
        unknown_target_amounts=sum(row["amount"] == "UNKNOWN" for row in targets),
        unknown_excluded_t_amounts=sum(row["amount"] == "UNKNOWN" and (row["issue"], row["date"]) ==
                                       ("3", "2020-10-08") for row in keys),
        prefix_checks=dict(Counter(row["status"] for row in prefixes)),
        year_end=boundaries, reference_b_sensitivity=sensitivity, h_unconfirmed_window=h_case,
        comparison_at_boundary=[dates["2019", "H", "2019-12-31"], dates["2020", "H", "2019-12-31"]],
        restrictions=dict(broker_settlement="UNKNOWN", actual_usable_cash="UNKNOWN", nav_increment="STOP",
                          published_documentary_patches_applied="0", new_trading="STOP"),
    )
    return dict(daily_schedule=daily, claim_keys=keys, year_end=boundaries, after_window=out_window,
                sensitivity_b=sensitivity, unconfirmed_h=h_case, prefix_checks=prefixes), summary
