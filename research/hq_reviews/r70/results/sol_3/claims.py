"""Остатки требований и условные границы потоков в прежних книгах"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D


YEARS = {2019: 253, 2020: 254, 2021: 253}
MODELS = ("H", "B", "M")
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Close:
    date: str
    nav: D
    cash: D
    pending: D
    rights: D
    equity: D
    count: int | None = None
    earned: D | None = None
    paid: D | None = None


def require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def validate_close(close, key):
    require(date.fromisoformat(close.date).isoformat() == close.date, (key, close.date))
    values = (close.cash, close.pending, close.rights, close.equity, close.nav)
    require(all(v.is_finite() for v in values), (key, close.date, "nonfinite"))
    require(close.rights >= 0 and sum(values[:4]) == close.nav, (key, close.date, "NAV"))
    if close.count is not None:
        require(close.count >= 0 and (close.rights == 0 or close.count > 0), (key, close.date, "count"))


def index_books(rows):
    table = {(int(r["year"]), r["model"]): r for r in rows}
    require(table.keys() == {(y, m) for y in YEARS for m in MODELS} and len(table) == len(rows), "books")
    return table


def archive_accounts(daily_rows, book_rows, field_rows):
    books, fields = index_books(book_rows), index_books(field_rows)
    grouped = defaultdict(list)
    for row in daily_rows:
        key = int(row["year"]), row["model"]
        require(key in books, key)
        close = Close(row["date"], D(row["nav_usd"]), D(row["settled_cash_usd"]), D(row["unsettled_sales_usd"]),
                      D(row["dividend_receivables_usd"]), D(row["marked_positions_usd"]), int(row["receivable_count"]))
        validate_close(close, key)
        grouped[key].append(close)
    require(grouped.keys() == books.keys(), "daily books")
    for year, length in YEARS.items():
        dates_held = None
        for model in MODELS:
            key = year, model
            data, book, field = grouped[key], books[key], fields[key]
            dates = [x.date for x in data]
            require(len(dates) == length and dates == sorted(set(dates)), (key, "calendar"))
            require((dates[0], dates[-1]) == (f"{year - 1}-12-31", f"{year}-12-31"), (key, "endpoints"))
            require(dates_held is None or dates == dates_held, (key, "common dates"))
            dates_held = dates
            require((field["first"], field["last"], int(field["dates"])) == (dates[0], dates[-1], length), key)
            require(int(book["accounting_independent_daily_nav_marks"]) == length, key)
            require(book["status"] == field["source_status"] == ("ABSENT" if year == 2020 else "complete"), key)
            require(field["paired_fields"] == "MATCH" and field["admission_new_version"] == "NOT_GRANTED", key)
            require(data[0].nav == D(100_000), (key, "starting capital"))
            closing = data[-1]
            require(closing.nav == D(book["accounting_terminal_nav_usd"]) and
                    closing.rights == D(book["accounting_ending_receivables_usd"]) and
                    closing.pending == D(book["accounting_ending_unsettled_sales_usd"]), (key, "accounting"))
    return grouped, books


def lower_flows(delta):
    """Минимальные приращение и списание при заданной разности"""
    zero = type(delta)(0)
    return max(delta, zero), max(-delta, zero)


def daily_bounds(year, model, closes):
    rows = []
    for previous, close in zip(closes, closes[1:]):
        change = close.rights - previous.rights
        count_change = close.count - previous.count
        earned, paid = lower_flows(change)
        opened, released = lower_flows(count_change)
        rows.append(dict(year=year, model=model, date=close.date, previous_date=previous.date,
                         rights_usd=close.rights, receivable_count=close.count,
                         rights_delta_usd=change, receivable_count_delta=count_change,
                         accrual_lower_usd=earned, payment_lower_usd=paid,
                         opened_count_lower=opened, released_count_lower=released,
                         positive_count_zero_sum=close.count > 0 and close.rights == 0))
    return rows


def gross_cases(year, model, gross, accrual_floor, payment_floor):
    """Две трактовки одного скаляра при чистом переходе права в деньги"""
    cases = []
    delta = accrual_floor - payment_floor
    for meaning, floor in (("ACCRUALS", accrual_floor), ("PAYMENTS", payment_floor)):
        residual = gross - floor if gross is not None else None
        fits = residual is not None and residual >= 0
        status = UNKNOWN if residual is None else "COMPATIBLE" if fits else "STOP"
        earned = gross if meaning == "ACCRUALS" or gross is None else gross + delta
        paid = gross if meaning == "PAYMENTS" or gross is None else gross - delta
        cases.append(dict(year=year, model=model, assumed_gross_meaning=meaning, accounting_gross_usd=gross,
                          corresponding_floor_usd=floor, gross_minus_floor_usd=residual,
                          conditional_status=status, conditional_accruals_usd=earned if fits else None,
                          conditional_payments_usd=paid if fits else None,
                          overlap_total_usd=residual if fits else None,
                          daily_aggregate_flows_identified="YES_IF_ASSUMPTIONS_HOLD" if fits and residual == 0 else "NO",
                          actual_field_meaning_status=UNKNOWN, actual_credit_status=UNKNOWN))
    return cases


def annual_claims(year, model, closes, book, daily):
    first, last = closes[0], closes[-1]
    rights_sum = sum(c.rights for c in closes[1:])
    maximum = max(c.rights for c in closes[1:])
    count_rows = [r for r in daily if r["positive_count_zero_sum"]]
    earned = sum(r["accrual_lower_usd"] for r in daily)
    paid = sum(r["payment_lower_usd"] for r in daily)
    opens = sum(r["opened_count_lower"] for r in daily)
    releases = sum(r["released_count_lower"] for r in daily)
    require(earned - paid == last.rights - first.rights, (year, model, "rights delta"))
    require(opens - releases == last.count - first.count, (year, model, "count delta"))
    gross = book["accounting_gross_distributions_usd"]
    gross = D(gross) if gross else None
    release_field = book["accounting_released_dividend_claims"]
    release_field = int(release_field) if release_field else None
    released_compatible = release_field is not None and release_field >= releases
    return dict(year=year, model=model, source_status=book["status"], start=first.date, end=last.date,
                closes_excluding_start=len(daily), start_rights_usd=first.rights, end_rights_usd=last.rights,
                start_count=first.count, end_count=last.count, accounting_terminal_rights_usd=last.rights,
                max_rights_usd=maximum, first_max_date=next(c.date for c in closes[1:] if c.rights == maximum),
                sum_closing_rights_usd=rights_sum, mean_rights_usd=(rights_sum / len(daily)).quantize(D("0.000001")),
                days_positive_amount=sum(c.rights > 0 for c in closes[1:]),
                days_positive_count=sum(c.count > 0 for c in closes[1:]),
                days_positive_count_zero_sum=len(count_rows),
                positive_count_zero_sum_dates=" ".join(r["date"] for r in count_rows),
                days_count_rises=sum(r["receivable_count_delta"] > 0 for r in daily),
                days_count_falls=sum(r["receivable_count_delta"] < 0 for r in daily),
                days_count_flat=sum(r["receivable_count_delta"] == 0 for r in daily),
                accrual_lower_usd=earned, payment_lower_usd=paid, opened_count_lower=opens,
                released_count_lower=releases, accounting_released_dividend_claims=release_field,
                hypothetical_opened_if_releases_count=release_field + last.count - first.count if released_compatible else None,
                accounting_gross_distributions_usd=gross, conditional_cashflow_bound="ONLY_ACCRUALS_AND_PAYMENTS",
                payment_dates_status=UNKNOWN, spendability_status=UNKNOWN)


def synthetic_worlds():
    """Один путь остатков при трех вымышленных наборах начислений и выплат"""
    rows = []
    for world, replacement_day in (("EARLY_SWAP", 2), ("LATE_SWAP", 3), ("NO_SWAP", None)):
        balance, count = 0, 0
        for day in range(5):
            accrued_count = int(day in (1, replacement_day))
            paid_count = int(day in (4, replacement_day))
            accrued, paid = 10 * accrued_count, 10 * paid_count
            balance += accrued - paid
            count += accrued_count - paid_count
            rows.append(dict(scope="SYNTHETIC_ONLY", world=world, close=day, accrued_usd=accrued, paid_usd=paid,
                             open_usd=balance, open_count=count))
    return rows
