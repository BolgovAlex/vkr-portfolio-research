"""Сверка прав, выплат и дат без пересчета сохраненных счетов"""

import csv
from bisect import bisect_left
from collections import Counter, defaultdict
from fractions import Fraction

from api import (
    MICRO, UNKNOWN, accrual, day, issue_number, nominal_unit_available,
    optional_term, rate_value, whole,
)


MODELS = ("H", "B", "M")
FOCUS = {
    (157, "2020-02-06"): "FE",
    (249, "2020-06-12"): "MRK",
    (3, "2020-10-08"): "T",
    (249, "2020-12-14"): "MRK",
}


def usd(amount):
    return Fraction(amount, MICRO)


def _read(folder, table):
    with (folder / f"{table}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _index(rows, key, label):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError(f"{label}: DUPLICATE_KEY {k}")
        result[k] = row
    return result


def _session_key(row):
    return issue_number(row["issue"]), day(row["date"]).isoformat()


def _lot_key(row):
    return row["model"], *_session_key(row)


def _right_key(row):
    return row["model"], issue_number(row["issue"]), day(row["origin"]).isoformat()


def _account_key(row):
    return row["model"], day(row["date"]).isoformat()


def _accounts(accounts):
    index = _index(accounts, _account_key, "accounts")
    calendars = {model: sorted(date for m, date in index if m == model) for model in MODELS}
    if set(m for m, _ in index) != set(MODELS) or not all(calendars.values()):
        raise ValueError("ACCOUNT_MODELS_OR_CALENDAR")
    return index, calendars


def _right_indexes(dividends):
    earned = _index((r for r in dividends if r["kind"] == "earned"), _right_key, "earned")
    paid = _index((r for r in dividends if r["kind"] == "paid"), _right_key, "paid")
    if len(earned) + len(paid) != len(dividends):
        raise ValueError("UNKNOWN_DIVIDEND_ROW_KIND")
    if missing := paid.keys() - earned.keys():
        raise ValueError(f"PAYMENT_WITHOUT_EARNING: {min(missing)}")
    return earned, paid


def _at(dates, position):
    return dates[position] if position < len(dates) else None


def _match_quantity(key, earned, lots):
    lot = lots.get(key)
    quantity = whole(earned["prior"]) if earned is not None else None
    lot_quantity = whole(lot["prior"]) if lot is not None else None
    if quantity is not None and lot_quantity is not None and lot_quantity != quantity:
        raise ValueError(f"PRIOR_QUANTITY_MISMATCH: {key}")
    if quantity is not None:
        return quantity
    return lot_quantity


def _payment_for(key, earned, paid, dates):
    expected = _at(dates, bisect_left(dates, earned["planned"]))
    if paid is None:
        return "DUE_AFTER_R68" if expected is None else "NO_RECORDED_PAYMENT"
    if paid["date"] != expected or paid["planned"] != earned["planned"]:
        raise ValueError(f"SAVED_PAYMENT_CALENDAR_MISMATCH: {key}")
    if whole(earned["amount_micro"]) != whole(paid["amount_micro"]):
        raise ValueError(f"SAVED_PAYMENT_AMOUNT_MISMATCH: {key}")
    return "RECORDED"


def _audit_rights(earned, paid, sessions, lots, accounts, calendars):
    rows = []
    flows = {"earned": Counter(), "paid": Counter()}
    for key in sorted(earned, key=lambda k: (k[2], k[1], k[0])):
        model, issue, origin = key
        entry = earned[key]
        if (issue, origin) not in sessions or (model, origin) not in accounts:
            raise ValueError(f"EXPECTED_ORIGIN_MISSING: {key}")
        session = sessions[issue, origin]
        amount = accrual(entry, session)
        planned = day(entry["planned"])
        if planned < day(origin):
            raise ValueError(f"MODEL_TERM_BEFORE_ORIGIN: {key}")

        lot = lots.get(key)
        q_earned = whole(entry["prior"])
        _match_quantity(key, entry, lots)
        if q_earned and (lot is None or whole(lot["prior"]) is None):
            raise ValueError(f"MISSING_POSITIVE_ORIGIN_LOT: {key}")
        paid_row = paid.get(key)
        dates = calendars[model]
        payment_status = _payment_for(key, entry, paid_row, dates)

        recorded = whole(entry["amount_micro"])
        received = whole(paid_row["amount_micro"]) if paid_row is not None else None
        if recorded is None or (paid_row is not None and received is None):
            raise ValueError(f"SAVED_ACCOUNT_FLOW_UNKNOWN: {key}")
        flows["earned"][model, origin] += recorded
        if paid_row is not None:
            flows["paid"][model, paid_row["date"]] += received

        model_mark = Fraction(int(lot["close_cents"]), 100) if lot is not None else None
        s04_mark = rate_value(session["main"])
        due = optional_term(session["due"])
        rows.append({
            "model": model,
            "issue": issue,
            "origin": origin,
            "prior_shares": q_earned,
            "lot_row": lot is not None,
            "prior_shares_lot": whole(lot["prior"]) if lot is not None else None,
            "source_rate_usd_per_share": rate_value(session["rate"]),
            "source_due": due,
            "source_due_matches_model": None if due in (None, "AFTER_WINDOW") else due == entry["planned"],
            "model_due": entry["planned"],
            "model_close_usd": model_mark if lot is not None else "",
            "s04_close_usd": s04_mark,
            "origin_marks_equal": model_mark == s04_mark if model_mark is not None
                                  and s04_mark is not None else "",
            "observed_usd": amount["observed"],
            "implied_usd": amount["implied"],
            "delta_usd": amount["delta"],
            "accrual_status": amount["status"],
            "recorded_paid_date": paid_row["date"] if paid_row is not None else "",
            "prior_shares_on_recorded_payment": whole(paid_row["prior"])
                                                if paid_row is not None else "",
            "recorded_paid_usd": usd(received) if received is not None else "",
            "payment_record_status": payment_status,
            "open_usd_at_window_end": usd(recorded - (received if received is not None else 0)),
        })
    return rows, flows


def _book_totals(accounts, calendars, flows, rights):
    book_rows = []
    for model, dates in calendars.items():
        opening = whole(accounts[model, dates[0]]["rights_micro"])
        if opening is None:
            raise ValueError(f"UNKNOWN_OPENING_RIGHTS: {model}")
        observed_earned, observed_paid, previous = 0, 0, opening
        for offset, date in enumerate(dates):
            row = accounts[model, date]
            earned = flows["earned"][model, date]
            paid = flows["paid"][model, date]
            reported_flows = whole(row["earned_micro"]), whole(row["paid_micro"])
            if offset == 0 and reported_flows == (None, None) and (earned, paid) == (0, 0):
                continue
            if (earned, paid) != reported_flows:
                raise ValueError(f"DAILY_FLOW_MISMATCH: {model}/{date}")
            balance = whole(row["rights_micro"])
            if balance != previous + earned - paid:
                raise ValueError(f"DAILY_RIGHTS_MISMATCH: {model}/{date}")
            observed_earned += earned
            observed_paid += paid
            previous = balance

        book_rights = [row for row in rights if row["model"] == model]
        outstanding = sum(row["open_usd_at_window_end"] for row in book_rights)
        if usd(previous - opening) != outstanding:
            raise ValueError(f"OPEN_RIGHTS_MISMATCH: {model}")
        book_rows.append({
            "model": model, "opening_date": dates[0], "closing_date": dates[-1],
            "account_rows": len(dates), "transitions_checked": len(dates) - 1,
            "initial_rights_usd": usd(opening), "earned_usd": usd(observed_earned),
            "paid_usd": usd(observed_paid), "final_rights_usd": usd(previous),
            "positive_open_keys": sum(row["open_usd_at_window_end"] > 0 for row in book_rights),
        })
    return book_rows


def _corrections(obstacles, accounts, earned, lots, rights_by_key):
    rows = []
    seen = set()
    for correction in obstacles:
        if correction["corrected"] != "1":
            continue
        issue, date = _session_key(correction)
        if (issue, date) in seen:
            raise ValueError(f"DUPLICATE_CORRECTION: {issue}/{date}")
        seen.add((issue, date))
        rate = rate_value(correction["rate"])
        for model in MODELS:
            key = model, issue, date
            entry, lot = earned.get(key), lots.get(key)
            quantity = _match_quantity(key, entry, lots)
            if (model, date) not in accounts:
                exposure = "OUTSIDE_R68"
            elif entry is None and lot is None:
                exposure = "NO_POSITION_OR_RIGHT_ROW"
            elif quantity is None:
                exposure = "UNKNOWN_QUANTITY"
            else:
                exposure = "POSITIVE_QUANTITY" if quantity else "ZERO_QUANTITY"
            audit = rights_by_key.get(key)
            due = optional_term(correction["due"])
            if audit is not None and (rate, due) != (
                audit["source_rate_usd_per_share"], audit["source_due"]
            ):
                raise ValueError(f"SESSION_AND_CORRECTION_DISAGREE: {key}")
            applied = audit["implied_usd"] if audit is not None else None
            if audit is None and exposure == "ZERO_QUANTITY":
                applied = 0
            elif audit is None and exposure == "POSITIVE_QUANTITY" and rate is not None and (
                nominal_unit_available(correction, date)
            ):
                applied = quantity * rate
            rows.append({
                "issue": issue, "origin": date, "model": model, "exposure": exposure,
                "lot_row": lot is not None, "earned_row": entry is not None,
                "prior_shares": "" if exposure == "OUTSIDE_R68" else quantity,
                "corrected_rate_usd_per_share": rate, "corrected_due": due,
                "recorded_right_usd": "" if exposure == "OUTSIDE_R68" else (
                    audit["observed_usd"] if audit is not None else None
                ),
                "implied_right_usd": "" if exposure == "OUTSIDE_R68" else applied,
                "delta_usd": "" if exposure == "OUTSIDE_R68" else (
                    audit["delta_usd"] if audit is not None else None
                ),
            })
    return rows


def _delayed_availability(row, calendar):
    posting = row["recorded_paid_date"]
    amount = row["recorded_paid_usd"]
    if not posting:
        return dict(
            baseline_earliest_use=None, delayed_post_close=None, delayed_earliest_use=None,
            cash_delta_at_baseline_earliest_use_usd=None,
            rights_delta_at_original_close_usd=None,
            nav_delta_at_original_close_usd=None,
        )
    next_position = bisect_left(calendar, posting) + 1
    next_session = _at(calendar, next_position)
    return dict(
        baseline_earliest_use=next_session,
        delayed_post_close=next_session,
        delayed_earliest_use=_at(calendar, next_position + 1),
        cash_delta_at_baseline_earliest_use_usd=-amount if next_session is not None else None,
        rights_delta_at_original_close_usd=amount if next_session is not None else None,
        nav_delta_at_original_close_usd=0 if next_session is not None else None,
    )


def _focus(rights, calendars):
    rows = []
    for row in rights:
        key = row["issue"], row["origin"]
        if key not in FOCUS:
            continue
        q = row["prior_shares"]
        is_fe = FOCUS[key] == "FE"
        rows.append({
            "symbol": FOCUS[key], "issue": row["issue"], "origin": row["origin"],
            "model": row["model"], "prior_shares": q, "model_close_usd": row["model_close_usd"],
            "s04_close_usd": row["s04_close_usd"], "source_rate_usd_per_share": row["source_rate_usd_per_share"],
            "rate_implied_by_saved_model_usd_per_share": row["observed_usd"] / q if q else "",
            "source_due": row["source_due"], "model_due": row["model_due"],
            "observed_right_usd": row["observed_usd"], "recorded_post_close": row["recorded_paid_date"],
            "recorded_paid_usd": row["recorded_paid_usd"],
            "payment_record_status": row["payment_record_status"],
            "open_usd_at_window_end": row["open_usd_at_window_end"],
            "strict_transition": "STOP" if is_fe else UNKNOWN,
            "strict_stop_session": "2020-03-02" if is_fe else "",
            "actual_spendable": UNKNOWN,
            **_delayed_availability(row, calendars[row["model"]]),
        })
    return rows


def audit(shared):
    accounts, calendars = _accounts(_read(shared, "r68_accounts"))
    lots = _index(_read(shared, "r68_lots"), _lot_key, "lots")
    sessions = _index(_read(shared, "session"), _session_key, "session")
    earned, paid = _right_indexes(_read(shared, "r68_dividends"))
    rights, flows = _audit_rights(earned, paid, sessions, lots, accounts, calendars)
    rights_index = {(r["model"], r["issue"], r["origin"]): r for r in rights}
    book_rows = _book_totals(accounts, calendars, flows, rights)
    corrections = _corrections(_read(shared, "obstacles"), accounts, earned, lots, rights_index)
    return rights, book_rows, corrections, _focus(rights, calendars)
