"""Статическое соединение принятых таблиц R92, без повторного запуска."""

from collections import defaultdict

from analysis import MODELS, YEARS, R92
from pairing import Book, OUTSIDE, require


def _unique(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[f] for f in fields)
        require(key not in result, "/".join((label, *key)), "DUPLICATE_ARCHIVE_KEY")
        result[key] = row
    return result


def _int(row, name, key):
    value = row[name]
    require(isinstance(value, str) and value.isascii() and value.isdecimal(),
            f"{key}/{name}", "INVALID_ARCHIVE_INTEGER")
    return int(value)


def _position_maps(positions, daily, key):
    incoming, outgoing, equity = {}, {}, 0
    for row in positions:
        sid = row["security_id"]
        address = f"{key}/{sid}"
        require(sid in R92.base.SYNTHETIC_IDS, address, "INVALID_SYNTHETIC_SECURITY")
        qin, qout = (_int(row, field, address) for field in ("opening_qty", "closing_qty"))
        if qin:
            incoming[sid] = qin
        if qout:
            outgoing[sid] = qout
            mark = _int(row, "account_mark_cents", address)
            require(mark > 0, address, "MISSING_POSITIVE_HOLDING_MARK")
            equity += qout * mark * R92.CENT_MICRO
    require(equity == _int(daily, "stocks_micro", key), key, "ARCHIVE_POSITIONS_DO_NOT_SUM_TO_EQUITY")
    return incoming, outgoing


def _claim(archived, planned, event, amount, calendar, key):
    day = event["date"]
    pay = calendar.pay_close(planned, day, key)
    opening = calendar.strictly_after(calendar.sessions, pay) if pay != OUTSIDE else OUTSIDE
    signal = calendar.strictly_after(calendar.signals, pay) if pay != OUTSIDE else OUTSIDE
    expected = {
        "planned": planned, "source": "EARNED", "planned_pay_close": pay, "pay_close": pay,
        "available_open": opening, "first_confirmed_available_open": opening,
        "first_eligible_signal": signal, "first_decision_cash_date": signal,
        "end_state": "OPEN" if pay == OUTSIDE else "PAID",
        "observation_end": calendar.end,
    }
    require(_int(archived, "amount_micro", key) == amount
            and all(archived[k] == v for k, v in expected.items()), key, "ARCHIVE_CLAIM_TERMS_OR_TIMING_MISMATCH")
    return {**archived, "amount_micro": amount, "eligible_decision_logged":
            archived["eligible_decision_logged"] == "True" if signal != OUTSIDE else OUTSIDE}


def read_books(cases, calendars, daily_rows, position_rows, claim_rows, adapter):
    daily = _unique(daily_rows, ("year", "model", "date"), "daily")
    positions = _unique(position_rows, ("year", "model", "date", "security_id"), "positions")
    claims = _unique(claim_rows, ("year", "model", "origin", "security_id"), "claims")
    by_day = defaultdict(list)
    for k, row in positions.items():
        require(k[:3] in daily, "/".join(k), "POSITIONS_WITHOUT_ARCHIVE_DAY")
        by_day[k[:3]].append(row)
    books, used_days, used_claims = {}, set(), set()
    for year in YEARS:
        calendar = R92.Calendar(year, calendars[year])
        case = cases[year]
        require(case["label"] == "SYNTHETIC" and case["year"] == year
                and tuple(sorted(case["sessions"])) == calendar.sessions, year, "CASE_AND_CALENDAR_MISMATCH")
        for model in MODELS:
            current, historical, evidence = [], [], []
            previous = {}
            for day in calendar.sessions:
                key = year, model, day
                address = "/".join(key)
                require(key in daily, address, "ARCHIVE_DAY_MISSING")
                used_days.add(key)
                saved = daily[key]
                before, after = _position_maps(by_day[key], saved, address)
                require(before == previous, address, "ARCHIVE_POSITION_CHAIN_BROKEN")
                previous = after
                observation = case["sessions"][day]
                signal = observation["signal"]
                require(signal == calendar.signal_for(day), address, "ARCHIVE_SIGNAL_MISMATCH")
                events = sorted(observation["events"], key=lambda r: (r["security_id"], r["kind"]))
                for event in events:
                    sid = event["security_id"]
                    event_key = (*key, sid)
                    ref = "/".join(event_key)
                    require((event["year"], event["date"], event["signal"]) == (year, day, signal)
                            and sid in observation["ids"], ref, "EVENT_OUTSIDE_DATED_SLICE")
                    planned, rate = adapter.event_terms(event, year, ref)
                    q = before.get(sid, 0)
                    qty_after = after.get(sid, 0)
                    amount = q * rate
                    require(bool(q) == (event_key in claims), ref, "ARCHIVE_RIGHT_KEY_DIFFERS_FROM_OPENING_POSITION")
                    if q:
                        historical.append(_claim(claims[event_key], planned, event, amount, calendar, ref))
                        used_claims.add(event_key)
                    evidence.append({
                        "year": year, "date": day, "signal": signal, "security_id": sid, "kind": event["kind"],
                        "quantity_before": q, "quantity_after": qty_after, "source_status": event["status"],
                        "terms": "KNOWN", "rate_micro_per_share": rate, "planned": planned,
                        "planned_pay_close": calendar.pay_close(planned, day, ref), "earned_micro": amount,
                    })
                paid = _int(saved, "paid_micro", address)
                cash = _int(saved, "cash_micro", address)
                remaining = _int(saved, "rights_micro", address)
                sales = _int(saved, "sales_micro", address)
                nav = _int(saved, "nav_micro", address)
                require(nav == cash + remaining + sales + _int(saved, "stocks_micro", address),
                        address, "ARCHIVE_NAV_COMPONENT_MISMATCH")
                current.append({
                    "date": day, "signal": signal, "earned_micro": _int(saved, "earned_micro", address),
                    "paid_micro": paid, "open_claims_micro": remaining, "closing_cash_micro": cash,
                    "closing_unsettled_micro": sales, "closing_nav_micro": nav,
                    "decision_cash_micro": cash - paid if day in calendar.signals else OUTSIDE,
                })
            books[year, model] = Book(year, model, calendar.start, calendar.signals,
                                      tuple(current), tuple(evidence), tuple(historical), 0)
    require(used_days == daily.keys(), "archive/daily", "UNEXPECTED_ARCHIVE_DAY")
    require(used_claims == claims.keys(), "archive/claims", "ARCHIVE_RIGHT_WITHOUT_DATED_EVENT")
    return books
