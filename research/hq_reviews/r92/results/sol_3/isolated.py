"""Датированные одноразовые пробы прав без расчета траектории."""

from bisect import bisect_left
from collections import Counter
from datetime import date
from fractions import Fraction
from hashlib import sha256
import importlib.util
from itertools import combinations
import sys

from analysis import Calendar, CENT_MICRO, MICRO, OUTSIDE, UNKNOWN, _require


def load_adapter(root):
    path = root / "research/hq_reviews/r83/results/sol_3/adapter.py"
    pin = "7696bfe4aa1aa2beb612293c707e2d2c2e5b862d6a6a754c0e2b3c671cedeb99"
    _require(path.is_file() and sha256(path.read_bytes()).hexdigest() == pin, "r83/sol_3", "ADAPTER_HASH_MISMATCH")
    name = "_r92_sol3_pinned_r83_adapter"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _coverage(observation):
    counts = Counter()
    for event in observation["events"]:
        source = event["rows"]
        _require(isinstance(source, str) and source.isascii() and source.isdecimal() and not source.startswith("0"),
                 f"{event['year']}/{event['date']}/{event['security_id']}", "INVALID_EVENT_ROW_COUNT")
        counts[event["security_id"]] += int(source)
    return {sid: counts[sid] for sid in observation["ids"]}


def rights_request(year, day, observation, calendar_rows, before):
    return {
        "op": "rights", "synthetic": True, "year": year, "model": before["model"],
        "signal": observation["signal"], "date": day, "calendar": calendar_rows,
        "account": before, "ids": observation["ids"], "events": observation["events"],
        "coverage": _coverage(observation),
    }


def _marks_at(case, stamp):
    close = case["sessions"].get(stamp, {}).get("prices_cents", {})
    signal = case["signals"].get(stamp, {}).get("marks_cents", {})
    _require(all(close[sid] == signal[sid] for sid in close.keys() & signal.keys()),
             f"{case['year']}/{stamp}", "SIGNAL_CLOSE_OVERLAP_MISMATCH")
    return close | signal


def initial_account(stamp, stock=None, marks=None):
    stock = {} if stock is None else stock
    marks = {} if marks is None else marks
    nav = 100_000 * MICRO
    return {
        "model": "H", "date": stamp, "nav_micro": nav,
        "cash_micro": nav - sum(q * marks[sid] * CENT_MICRO for sid, q in stock.items()),
        "stock": stock, "marks_cents": marks, "unsettled": [], "rights": [],
    }


def _observation_account(case, previous, stock):
    prices = _marks_at(case, previous)
    missing = stock.keys() - prices.keys()
    _require(not missing, f"{case['year']}/{previous}/{'|'.join(sorted(missing))}", "MISSING_PREVIOUS_MARK", UNKNOWN)
    return initial_account(previous, stock, {sid: prices[sid] for sid in stock})


def _timing(calendar, day, plan):
    paid = calendar.pay_close(plan, day, f"{calendar.year}/{day}")
    opening = calendar.strictly_after(calendar.sessions, paid) if paid != OUTSIDE else OUTSIDE
    origin_date = date.fromisoformat(day)
    def days(stamp):
        return None if stamp == OUTSIDE else (date.fromisoformat(stamp) - origin_date).days
    def steps(stamp):
        return None if stamp == OUTSIDE else bisect_left(calendar.sessions, stamp) - bisect_left(calendar.sessions, day)
    return {
        "planned": plan, "model_pay_close": paid, "model_available_open": opening,
        "origin_to_pay_calendar_days": days(paid), "origin_to_pay_sessions": steps(paid),
        "pay_to_available_calendar_days": None if opening == OUTSIDE else days(opening) - days(paid),
        "pay_to_available_sessions": None if opening == OUTSIDE else steps(opening) - steps(paid),
        "origin_to_available_calendar_days": days(opening), "origin_to_available_sessions": steps(opening),
        "observation_end": calendar.end,
        "observed_calendar_days_since_origin": (date.fromisoformat(calendar.end) - origin_date).days,
        "observed_sessions_since_origin": len(calendar.sessions) - 1 - bisect_left(calendar.sessions, day),
    }


def event_examples(case, calendar_rows, adapter):
    year = case["year"]
    calendar = Calendar(year, calendar_rows)
    _require(case["label"] == "SYNTHETIC" and tuple(sorted(case["sessions"])) == calendar.sessions,
             year, "CASE_IS_NOT_PINNED_SYNTHETIC_GRID")
    rows, probe_rows, refusals = [], [], []
    for i, day in enumerate(calendar.sessions):
        observation = case["sessions"][day]
        events = sorted(observation["events"], key=lambda e: (e["security_id"], e["kind"]))
        if not events:
            continue
        previous = calendar.sessions[i - 1] if i else calendar.start
        stock = {event["security_id"]: 100 for event in events}
        account = _observation_account(case, previous, stock)
        request = rights_request(year, day, observation, calendar_rows, account)
        held = adapter.process(request)
        held_status = held["status"]
        if held_status != "OK":
            refusals.append({"year": year, "date": day, "scenario": "SELL_ALL_100", "response": held})
        when_held = {(claim["security_id"], claim["origin"]): claim for claim in held.get("earned", [])}
        if held_status == "OK":
            _require(when_held.keys() == {(e["security_id"], day) for e in events},
                     f"{year}/{day}", "R83_HELD_INCOMPLETE_EVENT_KEYS")
        for event in events:
            sid, event_key = event["security_id"], (event["security_id"], day)
            key = f"{year}/{day}/{sid}"
            _require(event_key[0] in observation["prices_cents"], key, "MISSING_EVENT_CLOSE", UNKNOWN)
            price = observation["prices_cents"][sid]
            _require(type(price) is int and price > 0, key, "INVALID_EVENT_CLOSE")
            planned, per_share = adapter.event_terms(event, year, key)
            timing = _timing(calendar, day, planned)
            basis = 100 * price * CENT_MICRO
            correct = 100 * per_share
            bp = Fraction(10_000 * correct, basis)
            key_fields = {"year": year, "date": day, "signal": observation["signal"], "security_id": sid,
                          "kind": event["kind"]}
            if held_status == "OK":
                _require(when_held.get(event_key, {}).get("amount_micro") == correct,
                         key, "R83_HELD_RATE_OR_ZERO_KEY_MISMATCH")
                paid_now = {(c["security_id"], c["origin"]): c for c in held["paid"]}
                open_now = {(c["security_id"], c["origin"]): c for c in held["rights"]}
                bucket = paid_now if timing["model_pay_close"] == day else open_now
                _require(bucket.get(event_key) == when_held[event_key], key, "R83_PAYMENT_BUCKET_MISMATCH")
            buy_account = _observation_account(case, previous, {k: v for k, v in stock.items() if k != sid})
            bought = adapter.process(rights_request(year, day, observation, calendar_rows, buy_account))
            bought_status = bought["status"]
            if bought_status == "OK":
                bought_keys = {(c["security_id"], c["origin"]) for c in bought["earned"]}
                expected = {(e["security_id"], day) for e in events if e["security_id"] != sid}
                _require(bought_keys == expected, key, "R83_RECOGNIZED_RETROACTIVE_RIGHT_OR_LOST_COCAPTURE")
            else:
                refusals.append({"year": year, "date": day, "security_id": sid,
                                 "scenario": "BUY_100_FROM_ZERO", "response": bought})
            rows.append({
                **key_fields, "event_status": event["status"], "rate_micro_per_share": per_share,
                "close_cents": price, "value_100_micro": basis, "right_100_micro": correct,
                "right_100_bp": bp, "date_events": len(events), "coverage_codes": len(observation["ids"]),
                "held_adapter_status": held_status, "held_adapter_rate_micro":
                    when_held[event_key]["amount_micro"] if held_status == "OK" else None,
                "buy_adapter_status": bought_status,
                **timing, "actual_payment_date": UNKNOWN, "actual_spendability": UNKNOWN,
            })
            for scenario, before, after, response in (
                ("SELL_ALL_100", 100, 0, held), ("BUY_100_FROM_ZERO", 0, 100, bought),
            ):
                amount, post = before * per_share, after * per_share
                error = post - amount
                probe_rows.append({
                    **key_fields, "scenario": scenario, "quantity_before": before, "quantity_after": after,
                    "value_100_micro": basis, "earned_micro": amount, "post_basis_earned_micro": post,
                    "post_basis_minus_base_micro": error,
                    "post_basis_minus_base_bp_of_100": Fraction(10_000 * error, basis),
                    "right_key_in_formula": bool(before),
                    "r83_right_key_observed": bool(before) if response["status"] == "OK" else None,
                    "evidence": "R83_VERIFIED" if response["status"] == "OK" else "ISOLATED_ARITHMETIC_ONLY",
                    "adapter_status": response["status"],
                    "adapter_issue": "|".join(f"{r['key']} {r['reason']}" for r in response.get("issues", [])),
                    "model_pay_close_if_right_exists": timing["model_pay_close"] if before else "",
                    "model_available_open_if_right_exists": timing["model_available_open"] if before else "",
                })
    return rows, probe_rows, refusals


def _event_key(row):
    return (row["date"], row["security_id"], row["kind"])


def rank_events(rows):
    results = []
    for year in sorted({r["year"] for r in rows}):
        scoped = sorted((r for r in rows if r["year"] == year), key=_event_key)
        reversal_pairs, tie_splits = [], []
        for a, b in combinations(scoped, 2):
            usd_gap = a["right_100_micro"] - b["right_100_micro"]
            relative_gap = a["right_100_bp"] - b["right_100_bp"]
            if usd_gap * relative_gap < 0:
                reversal_pairs.append([a, b])
            elif not usd_gap and relative_gap:
                tie_splits.append([a, b])
        groups = []
        for amount in sorted({r["right_100_micro"] for r in scoped}):
            same = [r for r in scoped if r["right_100_micro"] == amount]
            values = [r["right_100_bp"] for r in same]
            groups.append({"right_100_micro": amount, "events": len(same),
                           "min_bp": min(values), "max_bp": max(values)})
        results.append({
            "year": year, "events": len(scoped), "pairs": len(scoped) * (len(scoped) - 1) // 2,
            "strict_reversals": len(reversal_pairs), "dollar_ties_split_by_bp": len(tie_splits),
            "first_strict_reversal": reversal_pairs[0] if reversal_pairs else [],
            "first_dollar_tie_split": tie_splits[0] if tie_splits else [],
            "amount_groups": groups,
        })
    return results
