"""Парная сверка прав, выплат и доступной кассы по подтвержденным датам."""

from collections import defaultdict
from dataclasses import dataclass


UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"


class PairError(ValueError):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}
        super().__init__(f"{status} {key} {reason}")


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise PairError(status, key, reason)


@dataclass(frozen=True, slots=True)
class Book:
    year: str
    model: str
    start: str
    signals: tuple
    days: tuple
    events: tuple
    claims: tuple
    opening_claims_micro: int


def _unique(rows, fields, key):
    result = {}
    for row in rows:
        k = tuple(row[field] for field in fields)
        require(k not in result, key, "DUPLICATE_RIGHT_OR_EVENT")
        result[k] = row
    return result


def _claims_by_date(book):
    dates = tuple(r["date"] for r in book.days)
    index = {day: i for i, day in enumerate(dates)}
    require(len(index) == len(dates), book.model, "DUPLICATE_DAY_IN_RIGHTS_PATH")
    origin, paid, opening = (defaultdict(int) for _ in range(3))
    initial = 0
    for claim in book.claims:
        day = claim["origin"]
        amount = claim["amount_micro"]
        pay, available = claim["pay_close"], claim["first_confirmed_available_open"]
        key = f"{book.year}/{book.model}/{day}/{claim['security_id']}"
        require(type(amount) is int and amount >= 0, key, "INVALID_RIGHT_AMOUNT")
        if claim["source"] == "INITIAL":
            require(day <= book.start, key, "INITIAL_RIGHT_AFTER_START")
            initial += amount
        else:
            require(claim["source"] == "EARNED" and day in index, key, "EARNED_RIGHT_OUTSIDE_COMMON_WINDOW")
            origin[day] += amount
        if claim["end_state"] == "PAID":
            require(pay in index and day <= pay, key, "PAYMENT_OUTSIDE_COMMON_WINDOW")
            paid[pay] += amount
            i = index[pay]
            if i + 1 < len(dates):
                require(available == dates[i + 1], key, "AVAILABILITY_NOT_NEXT_CONFIRMED_OPEN")
                opening[available] += amount
            else:
                require(available in (UNKNOWN, OUTSIDE), key, "AVAILABILITY_OUTSIDE_COMMON_WINDOW")
        else:
            require(claim["end_state"] == "OPEN" and pay in (UNKNOWN, OUTSIDE) and available in (UNKNOWN, OUTSIDE),
                    key, "OPEN_RIGHT_WITH_REALIZED_PAYMENT")
    require(initial == book.opening_claims_micro, book.model, "INITIAL_CLAIMS_AMOUNT_MISMATCH")
    return origin, paid, opening


def _classify(left, right):
    ql, qr = left["quantity_before"], right["quantity_before"]
    if ql and qr:
        return "COMMON"
    if ql:
        return "LEFT_ONLY"
    if qr:
        return "RIGHT_ONLY"
    return "NEITHER"


def _paired_claims(left, right):
    a = _unique(left.claims, ("security_id", "origin"), left.model)
    b = _unique(right.claims, ("security_id", "origin"), right.model)
    ea = _unique(left.events, ("security_id", "date", "kind"), left.model)
    eb = _unique(right.events, ("security_id", "date", "kind"), right.model)
    missing = ea.keys() ^ eb.keys()
    if missing:
        sid, day, _ = min(missing, key=lambda k: (k[1], k[0], k[2]))
        raise PairError("STOP", f"{left.year}/{day}/{sid}", "DATED_EVENT_KEYS_MISMATCH")
    event_rows, used = [], set()
    for sid, day, kind in sorted(ea, key=lambda k: (k[1], k[0], k[2])):
        key = sid, day
        ra, rb = ea[sid, day, kind], eb[sid, day, kind]
        address = f"{left.year}/{day}/{sid}/{kind}"
        terms = ("signal", "source_status", "terms", "rate_micro_per_share", "planned", "planned_pay_close")
        require(all(ra[f] == rb[f] for f in terms), address, "DATED_EVENT_TERMS_MISMATCH")
        dl, dr = ra["earned_micro"], rb["earned_micro"]
        group = _classify(ra, rb)
        # Только поддержанный дивиденд формирует ключ права
        left_claim = a.get(key) if kind == "dividends" and ra["quantity_before"] else None
        right_claim = b.get(key) if kind == "dividends" and rb["quantity_before"] else None
        if kind == "dividends":
            require((left_claim is not None) == bool(ra["quantity_before"])
                    and (right_claim is not None) == bool(rb["quantity_before"]), address, "HELD_RIGHT_KEY_MISMATCH")
            require((0 if left_claim is None else left_claim["amount_micro"]) == dl
                    and (0 if right_claim is None else right_claim["amount_micro"]) == dr,
                    address, "CLAIM_AND_EARNED_AMOUNT_MISMATCH")
            if left_claim is not None or right_claim is not None:
                used.add(key)
        else:
            require(not (dl or dr), address, "UNSUPPORTED_EVENT_WITH_AMOUNT")
        event_rows.append({
            "security_id": sid, "origin": day, "kind": kind, "signal": ra["signal"],
            "source_status": ra["source_status"], "terms": ra["terms"],
            "rate_micro_per_share": ra["rate_micro_per_share"], "group": group,
            "planned": ra["planned"], "planned_pay_close": ra["planned_pay_close"],
            "left_opening_qty": ra["quantity_before"], "right_opening_qty": rb["quantity_before"],
            "left_closing_qty": ra["quantity_after"], "right_closing_qty": rb["quantity_after"],
            "left_earned_micro": dl, "right_earned_micro": dr, "earned_diff_micro": dl - dr,
            "left_claim": left_claim, "right_claim": right_claim,
        })
    for sid, day in sorted(a.keys() | b.keys(), key=lambda k: (k[1], k[0])):
        key = sid, day
        if key in used:
            continue
        initial = a.get(key), b.get(key)
        require(all(c is None or c["source"] == "INITIAL" for c in initial),
                f"{left.year}/{day}/{sid}", "EARNED_RIGHT_WITHOUT_DATED_EVENT")
        event_rows.append({
            "security_id": sid, "origin": day, "kind": "INITIAL",
            "signal": None, "source_status": None, "terms": "INITIAL", "rate_micro_per_share": None,
            "group": "INITIAL", "planned": None, "planned_pay_close": None,
            "left_opening_qty": None, "right_opening_qty": None,
            "left_closing_qty": None, "right_closing_qty": None,
            "left_earned_micro": 0, "right_earned_micro": 0, "earned_diff_micro": 0,
            "left_claim": initial[0], "right_claim": initial[1],
        })
    return sorted(event_rows, key=lambda r: (r["origin"], r["security_id"], r["kind"]))


def _add_book_day(row, dates, balance, key):
    earned_by_date, paid_by_date, opens_by_date = dates
    day = row["date"]
    opening_rights, cum_earned, cum_paid, cum_available = balance
    earned = earned_by_date[day]
    paid = paid_by_date[day]
    opening_cash = opens_by_date[day]
    open_rights = opening_rights + earned - paid
    require(earned == row["earned_micro"] and paid == row["paid_micro"] and open_rights == row["open_claims_micro"],
            key, "DAILY_RIGHTS_DO_NOT_RECONCILE")
    return (open_rights, cum_earned + earned, cum_paid + paid, cum_available + opening_cash), opening_cash


def reconcile(left, right):
    pair = f"{left.model}-{right.model}"
    dates = tuple(row["date"] for row in left.days)
    require(left.year == right.year and left.start == right.start and left.signals == right.signals
            and dates == tuple(row["date"] for row in right.days), pair, "DIFFERENT_COMPARISON_BOUNDARIES")
    require(bool(dates), f"{left.year}/{pair}", "NO_COMMON_TRANSITION", UNKNOWN)

    events = _paired_claims(left, right)
    contributions = defaultdict(lambda: {"LEFT_ONLY": 0, "RIGHT_ONLY": 0, "COMMON": 0, "NEITHER": 0})
    for event in events:
        if event["group"] != "INITIAL":
            contributions[event["origin"]][event["group"]] += event["earned_diff_micro"]

    left_claims, right_claims = _claims_by_date(left), _claims_by_date(right)
    ab = (left.opening_claims_micro, 0, 0, 0)
    bb = (right.opening_claims_micro, 0, 0, 0)
    initial_diff = ab[0] - bb[0]
    rows = []
    for a, b in zip(left.days, right.days, strict=True):
        day = a["date"]
        key = f"{left.year}/{pair}/{day}"
        require(a["signal"] == b["signal"], key, "WINDOW_SIGNAL_MISMATCH")
        opening = ab[0] - bb[0]
        ab, released_a = _add_book_day(a, left_claims, ab, f"{key}/{left.model}")
        bb, released_b = _add_book_day(b, right_claims, bb, f"{key}/{right.model}")
        closing, cum_earned, cum_paid, cum_available = (x - y for x, y in zip(ab, bb, strict=True))
        earned = a["earned_micro"] - b["earned_micro"]
        paid = a["paid_micro"] - b["paid_micro"]
        groups = contributions[day]
        require(sum(groups.values()) == earned, key, "EARNED_CONTRIBUTION_MISMATCH")
        require(opening + earned == closing + paid and initial_diff + cum_earned == closing + cum_paid,
                key, "PAIR_ROLL_FORWARD_MISMATCH")
        require(cum_paid - paid == cum_available, key, "PAIR_CASH_AVAILABLE_TOO_EARLY")
        is_signal = day in left.signals
        sales_gap = a["closing_unsettled_micro"] - b["closing_unsettled_micro"]
        rows.append({
            "date": day, "signal": a["signal"], "is_signal_close": is_signal,
            "opening_claims_diff_micro": opening,
            "earned_diff_micro": earned, "common_earned_diff_micro": groups["COMMON"],
            "left_only_earned_diff_micro": groups["LEFT_ONLY"], "right_only_earned_diff_micro": groups["RIGHT_ONLY"],
            "exclusive_earned_diff_micro": groups["LEFT_ONLY"] + groups["RIGHT_ONLY"],
            "paid_diff_micro": paid, "open_diff_micro": closing,
            "cumulative_earned_diff_micro": cum_earned, "cumulative_paid_diff_micro": cum_paid,
            "rights_available_today_diff_micro": released_a - released_b,
            "available_rights_cash_diff_micro": cum_available,
            "cash_diff_micro": a["closing_cash_micro"] - b["closing_cash_micro"],
            "sales_receivable_diff_micro": sales_gap,
            "nav_diff_micro": a["closing_nav_micro"] - b["closing_nav_micro"],
            "decision_rights_diff_micro": closing + paid if is_signal else None,
            "decision_all_claims_diff_micro": closing + paid + sales_gap if is_signal else None,
            "decision_cash_diff_micro": a["decision_cash_micro"] - b["decision_cash_micro"] if is_signal else None,
            "daily_residual_micro": opening + earned - paid - closing,
            "cumulative_residual_micro": initial_diff + cum_earned - cum_paid - closing,
        })

    end = rows[-1]
    decisions = [r for r in rows if r["is_signal_close"]]
    same = [r for r in rows if not r["earned_diff_micro"]]
    totals = {
        "initial_open_diff_micro": initial_diff,
        "earned_diff_micro": end["cumulative_earned_diff_micro"],
        "paid_diff_micro": end["cumulative_paid_diff_micro"], "open_diff_micro": end["open_diff_micro"],
        "available_rights_cash_diff_micro": end["available_rights_cash_diff_micro"],
        **{f"{f}_earned_diff_micro": sum(r[f"{f}_earned_diff_micro"] for r in rows)
           for f in ("common", "left_only", "right_only", "exclusive")},
        "equal_daily_earned_days": len(same),
        "equal_earned_paid_today_gap_days": sum(bool(r["paid_diff_micro"]) for r in same),
        "equal_earned_closing_paid_cash_gap_days": sum(bool(r["cumulative_paid_diff_micro"]) for r in same),
        "equal_earned_available_rights_cash_gap_days": sum(bool(r["available_rights_cash_diff_micro"]) for r in same),
        "equal_earned_account_cash_gap_days": sum(bool(r["cash_diff_micro"]) for r in same),
        "decision_dates": len(decisions),
        "decision_rights_gap_days": sum(bool(r["decision_rights_diff_micro"]) for r in decisions),
        "decision_all_claims_gap_days": sum(bool(r["decision_all_claims_diff_micro"]) for r in decisions),
        "decision_account_cash_gap_days": sum(bool(r["decision_cash_diff_micro"]) for r in decisions),
    }
    return {
        "status": "OK", "issues": [], "year": left.year, "pair": pair, "through": dates[-1],
        "transitions": len(rows), "rows": rows, "totals": totals, "claim_rows": events, "decisions": decisions,
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN, "actual_spendability": UNKNOWN,
    }
