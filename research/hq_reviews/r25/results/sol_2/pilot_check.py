"""Сверка записанных строк короткого опыта без вызова расчета пути"""

from common import (
    BASE, JAN, MARKET, PILOT, SHORT_CALENDAR, SHORT_END, START,
    amount, decimal_text, digest, issue, require, rows,
)


BOOKS = "BHM"
PARTS = ("settled", "unsettled", "rights", "equity", "nav")
RIGHT_KEY = ("model", "security_id", "origin")
DAILY_COLS = ("model", "date", "nav_identity", "prefix_match", "published_match", "nav_difference_usd", "status")
STATE_COLS = ("model", "signal", "positions", "prefix_state_match", "positions_match", "marks_match",
              "cash_match", "pending_match", "rights_match", "equity_match", "nav_match", "status")
RIGHT_COLS = ("model", "security_id", "origin", "scheduled_date", "amount_usd", "prefix_open",
              "planned_at_signal", "open_at_end", "status")


def signed_parts(row, fields):
    return tuple(amount(row[field]) for field in fields)


def nav_check(row):
    fields = tuple(f"archive_{f}_usd" for f in PARTS)
    cash, pending, rights, stocks, nav = signed_parts(row, fields)
    return cash + pending + rights + stocks - nav


def as_index(data, key_fields):
    idx = {tuple(r[k] for k in key_fields): r for r in data}
    require(len(idx) == len(data), "duplicate_" + "_".join(key_fields))
    return idx


def right_values(source, planned=False):
    selected = [r for r in source if not planned or r.get("signal") == JAN]
    return {key: (row["scheduled_date"], amount(row["amount_usd"]))
            for key, row in as_index(selected, RIGHT_KEY).items()}


def remaining_rights(postings, schedule, cut):
    opened = {}
    seen = set()
    for row in sorted(postings, key=lambda x: (x["date"], x["type"])):
        if row["date"] > cut:
            continue
        key = tuple(row[f] for f in RIGHT_KEY)
        typ = row["type"]
        date = row["date"]
        value = amount(row["amount_usd"])
        require((key, typ) not in seen and value >= 0, "duplicate_or_invalid_right")
        seen.add((key, typ))
        planned_date = schedule[key[1:]]
        if typ == "dividend_entitlement":
            require(date == key[2] <= planned_date, "entitlement_date")
            opened[key] = (planned_date, value)
        else:
            require(typ == "dividend_payment" and row["date"] == planned_date and
                    opened.get(key) == (planned_date, value), "payment_unmatched")
            del opened[key]
    return opened


def check_pilot(root, verified, log):
    def take(path):
        return rows(root / path) if path in verified else []

    def records(phase, file):
        return take(PILOT / phase / (file + ".csv"))

    # Три файла daily и две сохраненные версии счета сверяются без вызова replay
    manifest = as_index(take(BASE / "pilot/manifest.csv"), ("model", "file"))
    full = as_index(records("full", "expected_daily"), ("book", "date"))
    prefix = as_index(records("prefix", "expected_daily"), ("book", "date"))
    dates = [r["date"] for r in take(SHORT_CALENDAR) if START <= r["date"] <= SHORT_END]
    expect = {(m, d) for m in BOOKS for d in dates}
    expected_prefix = {(m, d) for m, d in expect if d <= JAN}
    if set(full) != expect or set(prefix) != expected_prefix or (len(expect), len(expected_prefix)) != (69, 66):
        issue(log, "STOP", PILOT, "daily_keys")
    public = {}
    for model in BOOKS:
        path = PILOT / model / "daily.csv"
        by_model = as_index(take(path), ("book", "date"))
        want = manifest.get((model, "daily.csv"))
        if path not in verified or not want or digest(root / path) != want["nominal_sha256"] or len(by_model) != 23:
            issue(log, "STOP", path, "published_daily_receipt", model=model)
        public.update(by_model)

    checks = []
    fields = tuple(f"archive_{f}_usd" for f in PARTS)
    for model, date in sorted(expect):
        row, prev, saved = (items.get((model, date)) for items in (full, prefix, public))
        gap = nav_check(row) if row is not None else None
        nav_ok = gap == 0
        prefix_ok = (row is not None and prev is not None and
                     signed_parts(row, fields) == signed_parts(prev, fields)) if date <= JAN else None
        public_ok = row == saved and row is not None
        outcome = "PASS" if nav_ok and prefix_ok is not False and public_ok else "STOP"
        checks.append(dict(zip(DAILY_COLS, (model, date, int(nav_ok), "" if prefix_ok is None else int(prefix_ok),
                                            int(public_ok), decimal_text(gap), outcome))))
        if outcome != "PASS":
            issue(log, "STOP", PILOT, "daily_components_or_prefix", model=model, date=date)

    holdings_cols = ("model", "signal", "security_id")
    old_held = as_index(records("prefix", "holdings"), holdings_cols)
    new_held = as_index(records("full", "holdings"), holdings_cols)
    states = ("model", "signal")
    old_state = as_index(records("prefix", "state"), states)
    new_state = as_index(records("full", "state"), states)
    if len(new_held) != 106 or old_held != new_held:
        issue(log, "STOP", PILOT, "holdings_prefix_mismatch")
    if len(new_state) != 6 or old_state != new_state:
        issue(log, "STOP", PILOT, "state_prefix_mismatch")

    old_open = right_values(records("prefix", "open_rights"))
    old_planned = right_values(records("prefix", "planned_open_rights"), planned=True)
    new_planned = right_values(records("full", "planned_open_rights"), planned=True)
    new_open = right_values(records("full", "open_rights"))
    prefix_events, full_events = (records(stage, "events") for stage in ("prefix", "full"))
    if prefix_events != [row for row in full_events if row["date"] <= JAN]:
        issue(log, "STOP", PILOT, "events_prefix_mismatch")
    schedule = {(r["security_id"], r["date"]): r["scheduled_date"]
                for signal in (START, JAN) for r in take(MARKET / signal / "events.csv")}
    try:
        by_jan = remaining_rights(full_events, schedule, JAN)
        by_end = remaining_rights(full_events, schedule, SHORT_END)
        prefix_by_jan = remaining_rights(prefix_events, schedule, JAN)
    except (ValueError, KeyError):
        by_jan, by_end, prefix_by_jan = {}, {}, {}
        issue(log, "STOP", PILOT, "rights_schedule_or_posting")
    if (len(by_jan), len(by_end)) != (9, 6):
        issue(log, "STOP", PILOT, "open_rights_key_count")

    rights_checks = []
    for key in sorted(old_open.keys() | old_planned.keys() | new_planned.keys() | by_jan.keys() | new_open.keys()):
        opening = by_jan.get(key)
        prefix_ok = opening is not None and opening == old_open.get(key) == prefix_by_jan.get(key)
        planned_ok = opening is not None and opening == old_planned.get(key) == new_planned.get(key)
        final_ok = new_open.get(key) == by_end.get(key)
        status = "PASS" if prefix_ok and planned_ok and final_ok else "STOP"
        values = (*key, opening[0] if opening else "", decimal_text(opening[1]) if opening else "",
                  int(prefix_ok), int(planned_ok), int(key in new_open) if final_ok else "", status)
        rights_checks.append(dict(zip(RIGHT_COLS, values)))
        if status != "PASS":
            issue(log, "STOP", PILOT, "open_right_mismatch", model=key[0], security_id=key[1], date=key[2])
    if new_open != by_end:
        issue(log, "STOP", PILOT, "ending_rights_mismatch")

    state_checks = []
    for signal in (START, JAN):
        marks = as_index(take(MARKET / signal / "marks.csv"), ("security_id",))
        active = {k[0] for k, row in marks.items() if row["active"] == "1"}
        for model in BOOKS:
            k = model, signal
            day = full.get(k, {})
            old, new = old_state.get(k), new_state.get(k)
            left = {key[2]: row for key, row in old_held.items() if key[:2] == k}
            right = {key[2]: row for key, row in new_held.items() if key[:2] == k}
            mark_ok = len(active) == 16 and active <= set(right) <= {k[0] for k in marks} and all(
                amount(r["mark_usd"]) == amount(marks[sid,]["mark_usd"]) and int(r["held_shares"]) >= 0
                for sid, r in right.items()
            )
            state_ok = bool(old) and old == new
            positions_ok = bool(right) and left == right
            eq = sum(int(r["held_shares"]) * amount(r["mark_usd"]) for r in right.values())
            right_value = sum(v[1] for key, v in by_jan.items() if key[0] == model) if signal == JAN else 0
            monetary = [False] * 5
            if new and day:
                cash, pending, rights, equity, nav = signed_parts(day, fields)
                monetary = [
                    cash == amount(new["settled_usd"]), pending == amount(new["unsettled_usd"]),
                    rights == amount(new["rights_usd"]) == right_value, equity == eq,
                    nav == amount(new["nav_usd"]) == cash + pending + rights + equity,
                ]
            outcome = "PASS" if all((state_ok, positions_ok, mark_ok, *monetary)) else "STOP"
            values = (*k, len(right), int(state_ok), int(positions_ok), int(mark_ok), *map(int, monetary), outcome)
            state_checks.append(dict(zip(STATE_COLS, values)))
            if outcome != "PASS":
                issue(log, "STOP", PILOT, "signal_state_mismatch", model=model, signal=signal)

    stats = {
        "nav_identities": sum(x["nav_identity"] for x in checks),
        "prefix_equal": sum(x["prefix_match"] == 1 for x in checks),
        "published_daily_equal": sum(x["published_match"] for x in checks),
        "matched_signal_states": sum(x["status"] == "PASS" for x in state_checks),
        "matched_january_states": sum(x["status"] == "PASS" and x["signal"] == JAN for x in state_checks),
        "holdings_compared": len(new_held),
        "rights_open_at_january": len(by_jan),
        "zero_rights_at_january": sum(value == 0 for _, value in by_jan.values()),
        "rights_open_at_end": len(by_end),
        "verified_january_right_keys": sum(x["status"] == "PASS" for x in rights_checks),
        "entitlements": sum(r["type"] == "dividend_entitlement" for r in full_events),
        "payments": sum(r["type"] == "dividend_payment" for r in full_events),
    }
    return checks, state_checks, rights_checks, stats
