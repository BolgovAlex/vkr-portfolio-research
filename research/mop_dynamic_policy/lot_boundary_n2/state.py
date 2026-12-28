"""Reconstruct the original N2 states from saved fills and dated S04 records"""

from collections import defaultdict
import csv
from datetime import datetime
from decimal import Context, Decimal as D, ROUND_HALF_EVEN, localcontext
import json
from pathlib import Path

import pyarrow.parquet as pq


BRANCHES = {
    "H": ("historical_standard", "history", "kelly"),
    "B": ("boosted_standard", "boosted_market", "kelly"),
    "M": ("markowitz_standard", "history", "markowitz"),
}
ORIGIN = "2019-12-31"
LAST_SIGNAL = "2020-11-30"
BOOKS = "research/mop_dynamic_policy/nominal_backtest/result.json"
FORECAST = "research/mop_dynamic_policy/nominal_forecast_tape/result.json"
RANKS = "research/mop_dynamic_policy/monthly_rank_tape/result.json"
DAILY_MARKS = "research/data_foundation/s04/development_daily_paths.parquet"
EVENTS = "research/data_foundation/s04/development_path_events.parquet"
CORRECTIONS = "research/stages/s04/close_acceptance/dividend_corrections.parquet"
GAPS = "research/stages/s04/close_acceptance/terminal/s04_nonterminal_bar_gaps.csv"
CONTINUATION_MARKS = "research/stages/s04/cash_continuity/exits/continuation_marks.csv"
CONTINUATION_EVENTS = "research/stages/s04/cash_continuity/exits/continuation_events.csv"
CASH_R2 = "research/stages/s04/cash_continuity/cash_overlay.csv"
CASH_R3 = "research/stages/s04/evidence_r3/cash/cash_overlay.csv"
SPLIT_TERMS = "research/stages/s04/cash_continuity/split_terms.csv"
XEL = "research/stages/s04/evidence_r3/market/xel_mark_overlay.csv"
SIGNAL_MARKS = "research/stage_close/s04_causal/nominal_signal_marks.parquet"
LEDGER_RULE = "research/stages/s04/joint_2020_r5/protocol.json"
RELEASES = "research/stages/s04/next/trade_dates.csv"
SESSIONS = "data/release_v1/market_inputs/sessions.csv"
SOURCE_PATHS = (
    BOOKS, FORECAST, RANKS, DAILY_MARKS, EVENTS, CORRECTIONS, GAPS, CONTINUATION_MARKS,
    CONTINUATION_EVENTS, CASH_R2, CASH_R3, SPLIT_TERMS, XEL, SIGNAL_MARKS, LEDGER_RULE,
    RELEASES, SESSIONS,
)
CLOSE = "nominal_close_candidate_usd"
REFERENCE = "close_nominal_candidate_usd"
ACCOUNT_FIELDS = (
    "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "nav_usd",
)
CTX = Context(prec=40, rounding=ROUND_HALF_EVEN)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_json(base, path):
    with (base / path).open("rb") as stream:
        return json.load(stream)


def csv_prefix(base, path, date_field="date"):
    with (base / path).open(encoding="utf-8-sig", newline="") as stream:
        return [row for row in csv.DictReader(stream)
                if ORIGIN <= row[date_field] <= LAST_SIGNAL]


def parquet_rows(base, path, columns, filters):
    return pq.read_table(base / path, columns=columns, filters=filters, use_threads=False).to_pylist()


def iso(value):
    return value.date().isoformat() if isinstance(value, datetime) else value


def date_key(row):
    return iso(row["date"]), row["security_id"]


def indexed(rows, key, label):
    output = {}
    for row in rows:
        k = key(row)
        require(k not in output, f"{label}: duplicate key {k}")
        output[k] = row
    return output


def dated_inputs(base, ids):
    filters = [
        ("date", ">=", datetime.fromisoformat(ORIGIN)),
        ("date", "<=", datetime.fromisoformat(LAST_SIGNAL)),
        ("security_id", "in", sorted(ids)),
    ]
    columns = ["date", "security_id", "signal_date", CLOSE, "quote_status",
               "cash_failure", "basis_failure"]
    original = parquet_rows(base, DAILY_MARKS, columns, filters)
    chronological = sorted(original, key=lambda row: row["signal_date"])
    selected = {}
    for row in chronological:
        key = date_key(row)
        require(iso(row["signal_date"]) < key[0], f"S04: unavailable anchor {key}")
        previous = selected.get(key)
        require(previous is None or previous["signal_date"] != row["signal_date"],
                f"S04: duplicate quote anchor {key}")
        selected[key] = row | {"source": DAILY_MARKS}

    def supplement(rows, key, column, source, status):
        target = selected[key]
        require(target[CLOSE] is None and not target["basis_failure"] and not target["cash_failure"],
                f"S04: unsupported quote supplement {key}")
        selected[key] = target | {CLOSE: rows[column], "source": source, "quote_status": status}

    for row in csv_prefix(base, GAPS):
        key = date_key(row)
        if key in selected and row["cta_consolidated_close_usd"]:
            require(row["price_status"] == "fresh_daily_close_candidate", f"S04: rejected gap quote {key}")
            supplement(row, key, "cta_consolidated_close_usd", GAPS,
                       "fresh_cta_daily_mark_for_missing_archive")
    for row in csv_prefix(base, CONTINUATION_MARKS):
        key = date_key(row)
        if key[1] in ids:
            require(key not in selected and row["signal_date"] < key[0], f"S04: overlapping carry {key}")
            selected[key] = row | {"source": CONTINUATION_MARKS, CLOSE: row[CLOSE] or None}
    for row in csv_prefix(base, XEL):
        key = date_key(row)
        if key[1] in ids:
            supplement(row, key, "nominal_close_usd", XEL, "issuer_historical_session_close")
    require(not csv_prefix(base, SPLIT_TERMS, "event_date"), "S04: unhandled split restoration in 2020 scope")

    fields = ["date", "security_id", "signal_date", "source_symbol", "event_type",
              "event_status", "cash_usd", "payable_on", "basis_failure", "cash_failure", "split_ratio"]

    def anchored_key(row):
        return *date_key(row), iso(row["signal_date"])

    events = indexed(parquet_rows(base, EVENTS, fields, filters), anchored_key, "S04 events")
    corrected = parquet_rows(base, CORRECTIONS, fields, filters)
    for row in corrected:
        key = anchored_key(row)
        require(key in events and events[key]["cash_failure"] and not row["cash_failure"],
                f"S04: invalid claim correction {key}")
        events[key] = row
    actions = {}
    for (day, sid, anchor), row in events.items():
        mark = selected.get((day, sid))
        if mark is not None and iso(mark["signal_date"]) == anchor:
            actions[day, sid] = row
    for row in csv_prefix(base, CONTINUATION_EVENTS):
        key = date_key(row)
        if key[1] not in ids:
            continue
        require(key not in actions and selected[key]["source"] == CONTINUATION_MARKS and
                row["signal_date"] == iso(selected[key]["signal_date"]), f"S04: invalid carried event {key}")
        actions[key] = row | {flag: row[flag].lower() == "true" for flag in ("cash_failure", "basis_failure")}
    for path in (CASH_R2, CASH_R3):
        for row in csv_prefix(base, path):
            key = date_key(row)
            event = actions.get(key)
            if (event and event["source_symbol"] == row["symbol"] and not event["basis_failure"] and
                    event["cash_failure"] and event["event_type"] == "dividends" and
                    event["event_status"] == "unresolved_cash_amount_or_payment"):
                actions[key] = event | {
                    "cash_failure": False, "cash_usd": row["amount_usd"], "payable_on": row["pay_date"],
                }
    return selected, actions


def signal_inputs(base, days, ids):
    filters = [
        ("signal_date", "in", [datetime.fromisoformat(day) for day in days]),
        ("security_id", "in", sorted(ids)), ("nominal_mark_admitted", "=", True),
    ]
    columns = ["signal_date", "security_id", REFERENCE, "signal_at_utc", "next_scheduled_session"]
    return indexed(parquet_rows(base, SIGNAL_MARKS, columns, filters),
                   lambda row: (iso(row["signal_date"]), row["security_id"]), "Signal references")


def orders(rows):
    return tuple((sid, D(q), D(limit)) for sid, q, limit in rows)


def positive_price(value, label):
    require(value is not None, f"Missing price {label}")
    price = D(str(value))
    require(price.is_finite() and price > 0, f"Invalid price {label}")
    return price


def reconstruct(model, book, rule, calendar, releases, selected, actions, references, universe):
    keys = sorted(book["signals"])
    submitted = {day: orders(batch) for day, _, batch in book["submitted"]}
    require(len(keys) == len(submitted) == 12 and set(keys) == set(submitted),
            f"{model}: unmatched signal schedule")
    daily = {r["date"]: r for r in book["daily"] if ORIGIN <= r["date"] <= LAST_SIGNAL}
    prior_fills = defaultdict(list)
    for day, sid, q, price, fee in book["fills"]:
        if ORIGIN <= day < LAST_SIGNAL:
            require(day in calendar and day not in keys, f"{model}: fill outside pre-signal sessions {day}")
            prior_fills[day].append((sid, D(q), D(price), D(fee)))
    fee_rate = D(rule["commission_bps_per_side"]) / 10000
    band = D(rule["limit_band"])
    balance = D(rule["initial_capital_usd"])
    pending = defaultdict(D)
    holdings = {}
    claims = {}
    count = 0
    history = []
    for day, session in calendar.items():
        pending.pop(day, None)
        for sid, units in holdings.items():
            event = actions.get((day, sid))
            if event is None:
                continue
            require(not (event["basis_failure"] or event["cash_failure"]),
                    f"{model}: unresolved held event {day} {sid}")
            ratio, dividend = D(str(event["split_ratio"])), D(str(event["cash_usd"]))
            require(ratio > 0 and dividend >= 0 and (ratio == 1 or dividend == 0),
                    f"{model}: invalid event terms {day} {sid}")
            holdings[sid] = units * ratio
            if dividend:
                payable = iso(event["payable_on"])
                require(payable is not None and payable >= day, f"{model}: unavailable pay date {day} {sid}")
                claims[(day, sid)] = (payable, units * dividend)

        for sid, qty, price, fee in prior_fills[day]:
            require(qty and price > 0 and abs(qty) * price * fee_rate == fee,
                    f"{model}: inconsistent saved fill {day} {sid}")
            units = holdings.get(sid, D(0)) + qty
            require(units >= 0, f"{model}: negative holding {day} {sid}")
            if units:
                holdings[sid] = units
            else:
                holdings.pop(sid, None)
            delta = -qty * price - fee
            balance += delta
            if qty < 0:
                require(day in releases and releases[day] > day, f"{model}: missing release {day}")
                pending[releases[day]] += delta
            count += 1

        payable = [key for key, (pay, _) in claims.items() if pay <= day]
        for key in payable:
            balance += claims.pop(key)[1]
        if day not in book["signals"]:
            continue
        saved = book["signals"][day]
        held = dict(holdings)
        require(held == {sid: D(qty) for sid, qty in saved["positions"].items()},
                f"{model}: saved positions differ {day}")
        targets = {sid: D(weight) for sid, weight in saved["targets"].items()}
        names = universe[day]
        require(targets.keys() == set(names) | held.keys() and
                all(value.is_finite() and value >= 0 for value in targets.values()) and
                sum(targets.values(), D(0)) <= 1 and
                all(not targets[sid] for sid in held.keys() - set(names)),
                f"{model}: saved targets differ from scenario universe {day}")
        holding_marks, provenance, reference_marks = {}, {}, {}
        next_sessions = set()
        for sid in sorted(held.keys() | targets.keys()):
            ref = references.get((day, sid))
            if ref:
                require(ref["signal_at_utc"] == datetime.fromisoformat(session["monthly_signal_at_utc"]),
                        f"{model}: signal timestamp differs {day} {sid}")
                next_sessions.add(iso(ref["next_scheduled_session"]))
                reference_marks[sid] = positive_price(ref[REFERENCE], (day, sid, "reference"))
            if sid in held:
                row = selected.get((day, sid))
                require(row is not None and row["basis_failure"] in (False, "False"),
                        f"{model}: missing held close basis {day} {sid}")
                holding_marks[sid] = positive_price(row[CLOSE], (day, sid, "held"))
                provenance[sid] = (row["source"], iso(row["signal_date"]), row["quote_status"])
        require(len(next_sessions) == 1 and all((day, sid) in references for sid in names),
                f"{model}: missing dated signal support {day}")
        scheduled = next(iter(next_sessions))
        require(day < scheduled, f"{model}: invalid next session {day}")
        marks = reference_marks | holding_marks
        require(targets.keys() | held.keys() <= marks.keys(), f"{model}: missing pricing universe {day}")
        equity = sum((qty * holding_marks[sid] for sid, qty in held.items()), D(0))
        unsettled = sum(pending.values(), D(0))
        cash = balance - unsettled
        receivables = sum((amount for _, amount in claims.values()), D(0))
        nav = balance + receivables + equity
        values = (cash, unsettled, receivables, nav)
        require(cash >= 0 and all(val == D(saved[field]) == D(daily[day][field])
                                  for field, val in zip(ACCOUNT_FIELDS, values, strict=True)) and
                equity == D(daily[day]["marked_positions_usd"]) and
                len(held) == daily[day]["position_count"] and len(claims) == daily[day]["receivable_count"],
                f"{model}: saved cash or valuation differs from dated S04 {day}: {values}")
        require(submitted[day] == orders(saved["full_local_orders"]),
                f"{model}: standard branch modified the local order batch {day}")
        reserved = sum((q * p * (1 + fee_rate) for _, q, p in submitted[day] if q > 0), D(0))
        require(reserved <= cash, f"{model}: reserved buys exceed settled cash {day}")
        history.append({
            "model": model, "day": day, "universe": names, "scheduled_day": scheduled,
            "held": held, "targets": targets, "reference_marks": reference_marks,
            "holding_marks": holding_marks, "marks": marks, "holding_mark_provenance": provenance,
            "nav": nav, "cash": cash, "unsettled": unsettled, "receivables": receivables,
            "marked_equity": equity, "reserved_buys": reserved, "prefix_fill_count": count,
            "submitted": submitted[day], "fee": fee_rate, "band": band,
        })
    return history


def load(base: Path):
    """Read the fixed 2020 experiment after the caller has checked source hashes"""
    base = base.resolve()
    books = read_json(base, BOOKS)["branches"]
    forecasts = read_json(base, FORECAST)["signals"]
    ranks = read_json(base, RANKS)["signals"]
    rule = read_json(base, LEDGER_RULE)
    require(rule["first_session"] == ORIGIN and rule["last_signal"] == LAST_SIGNAL and
            rule["cash_interest_rate"] == "0", "Fixed ledger rule changed")
    dates = csv_prefix(base, SESSIONS, "session_date")
    calendar = {row["session_date"]: row for row in dates}
    days = tuple(day for day, row in calendar.items() if row["monthly_signal_at_utc"])
    require(len(days) == 12 and days[0] == ORIGIN and days[-1] == LAST_SIGNAL,
            "Expected 12 original decisions")
    universe = {}
    for day in days:
        ids = forecasts[day]["ids"]
        require(ids == ranks[day]["ids"] and len(ids) == len(set(ids)) and
                forecasts[day]["last_train_exit"] < day and
                all(end < day for _, _, end in ranks[day]["complete_intervals"]),
                f"Invalid dated model inputs {day}")
        universe[day] = tuple(ids)
    relevant_ids = {sid for ids in universe.values() for sid in ids}
    for series, forecast, method in BRANCHES.values():
        book = books[series]
        require((book["order_policy"], book["forecast"], book["method"]) == ("standard", forecast, method) and
                tuple(book["signals"]) == days, f"Unexpected book {series}")
        relevant_ids.update(sid for day, sid, *_ in book["fills"] if ORIGIN <= day < LAST_SIGNAL)
        relevant_ids.update(sid for day in days for sid in book["signals"][day]["targets"])
    releases = {row["trade_date"]: row["candidate_first_open_with_proceeds"]
                for row in csv_prefix(base, RELEASES, "trade_date")}
    selected, actions = dated_inputs(base, relevant_ids)
    references = signal_inputs(base, days, relevant_ids)
    with localcontext(CTX):
        return [state for model, (series, _, _) in BRANCHES.items() for state in
                reconstruct(model, books[series], rule, calendar, releases, selected, actions, references, universe)]
