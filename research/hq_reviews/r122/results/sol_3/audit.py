"""Проверка начислений и денежных агрегатов R70 на условной ведомости"""

import csv
from collections import Counter, defaultdict
from fractions import Fraction

from api import AFTER_WINDOW, UNKNOWN, accruals, book_key, issue_key, optional_amount


MONEY = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")


def _read(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _int(text, label):
    if not isinstance(text, str) or not text.removeprefix("-").isascii() or not text.removeprefix("-").isdecimal():
        raise ValueError(f"INVALID_INTEGER: {label}/{text!r}")
    return int(text)


def _index(rows, key, label):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError(f"DUPLICATE_{label}: {k}")
        result[k] = row
    return result


def fixture_inventory(calendar, fixture):
    """Адаптер только для изолированной проверки, без применения сплитов"""
    positions = {
        book_key(row, "CALENDAR"): {**row, "prior": {}, "positions": {}}
        for row in calendar
    }
    indexed = _index(fixture, lambda row: (book_key(row, "FIXTURE"), issue_key(row["issue"])),
                     "FIXTURE")
    for (key, issue), row in indexed.items():
        if key not in positions:
            raise ValueError(f"FIXTURE_WITHOUT_CALENDAR: {key}")
        prior = _int(row["prior"], "prior")
        closing = _int(row["closing"], "closing")
        if min(prior, closing) < 0:
            raise ValueError(f"NEGATIVE_FIXTURE_QUANTITY: {key}/{issue}")
        if prior:
            positions[key]["prior"][issue] = prior
        if closing:
            positions[key]["positions"][issue] = closing
    return [positions[key] for key in sorted(positions)]


def _trade_net(fills, dates):
    values = Counter()
    seen = set()
    for row in fills:
        key = book_key(row, "FILLS")
        issue = issue_key(row["issue"])
        ordinal = _int(row["ordinal"], "fill ordinal")
        full_key = (*key, ordinal)
        if key not in dates or ordinal < 0 or full_key in seen:
            raise ValueError(f"INVALID_OR_DUPLICATED_FILL_KEY: {full_key}")
        seen.add(full_key)
        q = _int(row["qty"], "fill qty")
        price = optional_amount(row["price"])
        fee = optional_amount(row["fee"])
        if not q or (price is not None and price <= 0) or (fee is not None and fee < 0):
            raise ValueError(f"INVALID_FILL_ECONOMICS: {full_key}/{issue}")
        if price is None or fee is None:
            values[key] = None
        elif key not in values or values[key] is not None:
            values[key] += -q * price - fee
    return values


def _sum(*values):
    return sum(values, Fraction(0)) if all(value is not None for value in values) else None


def _diff(new, old):
    return new - old if new is not None and old is not None else None


def reconcile(days, accounts, fills):
    """Сверяет совокупный денежный поток по трем отчетным компонентам"""
    dates = {book_key(row, "ACCRUAL_DAY") for row in days}
    if len(days) != len(dates):
        raise ValueError("DUPLICATE_ACCRUAL_DAY")
    account = _index(accounts, lambda row: book_key(row, "ACCOUNTS"), "ACCOUNTS")
    if account.keys() != dates:
        raise ValueError("ACCOUNTS_CALENDAR_MISMATCH")
    net = _trade_net(fills, dates)
    result = []
    previous = {}
    for day in sorted(days, key=lambda row: book_key(row, "ACCRUAL_DAY")):
        year, model, when = key = book_key(day, "ACCRUAL_DAY")
        cash, pending, rights = (optional_amount(account[key][field]) for field in MONEY)
        liquid_total = _sum(cash, pending)
        net_trade = net.get(key, Fraction(0))
        if (year, model) not in previous:
            if key in net:
                raise ValueError(f"FILL_ON_OPENING_CLOSE: {key}")
            delta_rights = nontrade_liquid = other = Fraction(0)
        else:
            old_rights, old_liquid = previous[year, model]
            delta_rights = _diff(rights, old_rights)
            nontrade_liquid = _diff(_diff(liquid_total, old_liquid), net_trade)
            other = _sum(delta_rights, nontrade_liquid)
        previous[year, model] = rights, liquid_total

        known = day["known_earned"]
        earned = day["earned"]
        residual = _diff(other, earned)
        observed_less_known = _diff(other, known)
        if residual is not None:
            status = "MATCH" if residual == 0 else "DIFF"
        else:
            status = UNKNOWN
        result.append(dict(
            year=year, model=model, date=when, known_earned_usd=known, earned_usd=earned,
            observed_cash_usd=cash, observed_unsettled_sales_usd=pending,
            observed_rights_usd=rights, trade_net_usd=net_trade,
            observed_delta_rights_usd=delta_rights, observed_nontrade_cash_sales_usd=nontrade_liquid,
            observed_other_usd=other, observed_other_minus_known_usd=observed_less_known,
            residual_if_complete_usd=residual, missing_issues="|".join(day["missing"]),
            status=status,
        ))
    return result


def claim_queue(days, inventory, actions, book_end):
    action = _index(actions, lambda row: (row["date"], row["issue"]), "ACTION")
    holdings = _index(inventory, lambda row: book_key(row, "INVENTORY"), "INVENTORY")
    queue = []
    for row in days:
        year, model, when = key = book_key(row, "ACCRUAL_DAY")
        state = holdings[key]
        for issue, amount in row["claims"].items():
            terms = action.get((when, issue))
            due = row["due"][issue]
            raw_due = terms["due"] if terms is not None else UNKNOWN
            corrected = terms is not None and terms["corrected"] == "1"
            if due is not None:
                schedule = "AFTER_BOOK" if due > book_end else "DATED_WITHIN_BOOK"
            else:
                schedule = "AFTER_S04_WINDOW" if raw_due == AFTER_WINDOW else UNKNOWN
            queue.append(dict(
                year=year, model=model, origin=when, issue=issue, prior=state["prior"][issue],
                closing=state["positions"].get(issue, 0), nominal_usd=amount,
                rate_usd_per_prior_share=optional_amount(terms["rate"]) if terms is not None else None,
                known_increment_vs_omitting_fix_usd=amount if corrected else "",
                corrected=corrected, coverage="COVERED" if terms is not None else "MISSING_ACTION_ROW",
                source_cash_status=terms["cash_status"] if terms is not None else UNKNOWN,
                planned_date=due, window=book_end, schedule=schedule,
                settlement_date=UNKNOWN, actual_spendable=UNKNOWN,
            ))
    return sorted(queue, key=lambda row: (
        row["planned_date"] is None, row["planned_date"] or "", row["origin"], int(row["issue"])
    ))


def _select(rows, year, model):
    return [row for row in rows if (row["year"], row["model"]) == (year, model)]


def _book_summary(cash_rows, queue):
    first, last = cash_rows[0], cash_rows[-1]
    declared = [row for row in queue if row["corrected"]]
    dated_after_end = [row for row in queue if row["schedule"] == "AFTER_BOOK"]
    return dict(
        year=first["year"], model=first["model"], start=first["date"], end=last["date"],
        dates=len(cash_rows), claim_rows=len(queue),
        unknown_amount_rows=sum(row["nominal_usd"] is None for row in queue),
        unknown_earned_days=sum(row["earned_usd"] is None for row in cash_rows),
        known_earned_usd=_sum(*(row["known_earned_usd"] for row in cash_rows)),
        documented_fix_rows=len(declared),
        documented_fix_known_usd=sum((row["nominal_usd"] for row in declared
                                      if row["nominal_usd"] is not None), Fraction(0)),
        dated_after_end_rows=len(dated_after_end),
        dated_after_end_known_usd=sum((row["nominal_usd"] for row in dated_after_end
                                       if row["nominal_usd"] is not None), Fraction(0)),
        after_s04_window_rows=sum(row["schedule"] == "AFTER_S04_WINDOW" for row in queue),
        observed_trade_net_usd=_sum(*(row["trade_net_usd"] for row in cash_rows)),
        observed_nontrade_cash_sales_usd=_sum(*(row["observed_nontrade_cash_sales_usd"] for row in cash_rows)),
        observed_other_usd=_sum(*(row["observed_other_usd"] for row in cash_rows)),
        observed_other_minus_known_usd=_sum(*(row["observed_other_minus_known_usd"] for row in cash_rows)),
        opening_cash_usd=first["observed_cash_usd"], closing_cash_usd=last["observed_cash_usd"],
        closing_unsettled_sales_usd=last["observed_unsettled_sales_usd"],
        closing_rights_usd=last["observed_rights_usd"],
        matched_complete_days=sum(row["status"] == "MATCH" for row in cash_rows),
        conflicting_complete_days=sum(row["status"] == "DIFF" for row in cash_rows),
    )


def audit(folder):
    tables = {name: _read(folder, name) for name in ("calendar", "fixture", "actions", "accounts", "fills")}
    cohorts = sorted({book_key(row, "CALENDAR")[:2] for row in tables["calendar"]})
    cash_rows, queue, books = [], [], []
    for year, model in cohorts:
        calendar = _select(tables["calendar"], year, model)
        fixture = _select(tables["fixture"], year, model)
        accounts = _select(tables["accounts"], year, model)
        fills = _select(tables["fills"], year, model)
        dates = {row["date"] for row in calendar}
        actions = [row for row in tables["actions"] if row["date"] in dates]
        inventory = fixture_inventory(calendar, fixture)
        days = accruals(calendar, inventory, actions)
        ledger = reconcile(days, accounts, fills)
        claims = claim_queue(days, inventory, actions, max(dates))
        cash_rows.extend(ledger)
        queue.extend(claims)
        books.append(_book_summary(ledger, claims))
    return cash_rows, queue, books
