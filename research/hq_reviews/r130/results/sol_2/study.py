"""Датированные решения и раздельная проверка старого держателя S04"""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction

from r128.results.sol_2.api import carry
from r129.results.sol_2.api import snapshot
from r130 import feed

from r130.results.sol_2.api import budget_at, capital_limit, prepare_prices


MODES = ("CORE", "V16", "C16")
CAPITALS = (10_000, 100_000, 1_000_000)
REFERENCE_CAPITAL = 100_000
QUOTE = "conditional_nominal_vendor_close"


def decimal_text(value, digits=9):
    return format(Decimal(value.numerator) / Decimal(value.denominator), f".{digits}f")


def freeze(signal):
    view = snapshot(signal)
    selections = {mode: feed.select(signal, mode) for mode in MODES}
    weights = {mode: feed.shares(signal, keys) for mode, keys in selections.items()}
    return {"signal": signal, "view": view, "selections": selections, "weights": weights}


def dated(root, reader, dates):
    """Перейти к следующей дате при пропуске отдельного блока"""
    stream = buffered = None
    for day in dates:
        if buffered is None:
            try:
                if stream is None:
                    stream = iter(reader(root, first=day, through=dates[-1]))
                buffered = next(stream)
            except (StopIteration, OSError, ValueError, KeyError):
                stream = None
                yield day, None
                continue
        if buffered["day"] < day:
            raise ValueError(f"Дублированный или обратный кадр {day}")
        if buffered["day"] == day:
            yield day, buffered
            buffered = None
        else:
            yield day, None
    if buffered is not None or (stream is not None and next(stream, None) is not None):
        raise ValueError("Кадр за правой границей")


def frozen_signals(root):
    for day, signal in dated(root, feed.signals, feed.DAYS):
        try:
            yield day, freeze(signal) if signal is not None else None
        except ValueError:
            yield day, None


def calendar(through):
    sessions = feed.sessions(through)
    return sessions, {day: index for index, day in enumerate(sessions)}


def month_span(start, end, calendar_index):
    sessions, index = calendar_index
    return sessions[index[start]:index[end] + 1]


def holding_input(start, end, frame, following, calendar_index):
    """Отобрать только даты старого пути и его общей сессии"""
    left_span = month_span(start, end, calendar_index)
    if frame is None or frame["start"] != start or frame["span"] != left_span:
        return None, "OLD_FRAME_GAP"
    censored = end == feed.END
    common = left_span[-1]
    if not censored:
        sessions, index = calendar_index
        common = sessions[index[end] + 1]
    expected = left_span[1:] + ([] if censored else [common])
    older, newer, actions = defaultdict(list), defaultdict(list), []
    for row in frame["nominal"]:
        if row["anchor"] == start:
            if row["date"] not in left_span[1:]:
                raise ValueError(f"Старая строка вне календаря {start}")
            older[row["security_id"]].append(row)
    for row in frame["actions"]:
        if not start < row["day"] <= end:
            raise ValueError(f"Действие вне старого кадра {end}")
        actions.append(row)

    status = "RIGHT_CENSORED" if censored else "NO_FOLLOWING"
    if not censored and following is not None:
        release = feed.CALENDAR[feed.CALENDAR.index(end) + 1]
        if following["start"] != end or following["day"] != release or following["span"] != month_span(end, release, calendar_index):
            return None, "FOLLOWING_FRAME_GAP"
        status = "OK"
        for row in following["nominal"]:
            if row["date"] != common:
                continue
            if row["anchor"] == start:
                older[row["security_id"]].append(row)
            elif row["anchor"] == end:
                newer[row["security_id"]].append(row)
        actions.extend(row for row in following["actions"] if end < row["day"] <= common)
    return (expected, older, newer, actions), status


def _local_edge(rows, edge):
    matches = [row for row in rows if row["date"] == edge and row["kind"] == "path"]
    if len(matches) > 1:
        raise ValueError(f"Дубль старой оценки {edge}")
    if not matches or matches[0]["quote"] != QUOTE or matches[0].get("basis_failure") is True:
        return None
    value = matches[0]["price"]
    try:
        number = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return number if number > 0 else None


def holding_evidence(start, end, key, expected, old, new, actions):
    """Контроль ожидаемых сессий до вызова R128"""
    edge = expected[-1]
    path_dates = [row["date"] for row in old if row["kind"] == "path"]
    if len(path_dates) != len(set(path_dates)):
        raise ValueError(f"Дубль сессии старого пути {start}")
    if set(path_dates) != set(expected):
        return {"old_price": _local_edge(old, edge), "old_holder_multiplier": None,
                "quantity_ok": None, "value_ok": None, "old_full_price_path": False,
                "reason": "OLD_CALENDAR_GAP"}
    return carry(start, end, key, edge, old + new, actions)


def holding_rows(decision, next_decision, mode, quantities, start, end, inputs, frame_status, cache):
    members = decision["view"]["members"]
    next_keys = defaultdict(list)
    if next_decision is not None:
        for ticker, row in next_decision["view"]["members"].items():
            if row["cusip"] is not None:
                next_keys[row["cusip"]].append(ticker)
    next_selected = set(next_decision["selections"][mode]) if next_decision is not None else set()
    result = {}
    for ticker, quantity in quantities.items():
        if quantity is None or quantity <= 0:
            continue
        key = members[ticker]["cusip"]
        next_match = next_keys.get(key, [])
        if end == feed.END:
            matching = "RIGHT_CENSORED"
        elif next_decision is None or len(next_match) > 1:
            matching = "UNKNOWN"
        elif not next_match:
            matching = "NO_DATED_CUSIP"
        else:
            matching = "SELECTED_NEXT" if next_match[0] in next_selected else "NOT_SELECTED_NEXT"

        evidence = {}
        new_entry = None
        if inputs is not None:
            days, older, newer, actions = inputs
            old, new = older.get(key, []), newer.get(key, [])
            if key not in cache:
                try:
                    cache[key] = holding_evidence(start, end, key, days, old, new, actions)
                except ValueError:
                    cache[key] = {"reason": "INVALID_HOLDING_EVIDENCE"}
            evidence = cache[key]
            if frame_status == "OK":
                new_entry = any(row["kind"] == "entry" for row in new)
        factor = evidence.get("old_holder_multiplier")
        reason = frame_status if frame_status not in ("OK", "RIGHT_CENSORED") else evidence.get("reason", frame_status)
        result[ticker] = {
            "initial_quantity": quantity,
            "old_quantity": None if factor is None else factor * quantity,
            "old_price": evidence.get("old_price"),
            "old_full_price_path": evidence.get("old_full_price_path", False),
            "quantity_ok": evidence.get("quantity_ok"), "value_ok": evidence.get("value_ok"),
            "new_entry": new_entry, "next_match": matching, "reason": reason,
            "state": "KEEP_OLD_IF_HELD", "delivery": "UNKNOWN",
        }
    return result


def _unavailable(weights):
    entries = {ticker: {"price": None, "reason": "ACCOUNT_UNAVAILABLE"} for ticker in weights}
    return weights, entries


def inspect_date(day, decision, next_decision, frame, following, calendar_index):
    """Применить один правый край к уже выбранным именам"""
    end = feed.CALENDAR[feed.CALENDAR.index(day) + 1]
    sessions, index = calendar_index
    edge = end if end == feed.END else sessions[index[end] + 1]
    entry = sessions[index[day] + 1]
    supply = None if frame is None else any(
        row["kind"] == "entry" and row["anchor"] == day and row["date"] == entry for row in frame["nominal"]
    )
    header = {"day": day, "end": end, "edge": edge, "entry": entry, "s04": supply, "right_censored": end == feed.END}
    if decision is None:
        return {"header": header, "modes": {}, "status": "SIGNAL_UNAVAILABLE"}
    try:
        holding, holding_status = holding_input(day, end, frame, following, calendar_index)
    except ValueError:
        holding, holding_status = None, "INVALID_HOLDING_FRAME"
    cache = {}
    results = {}
    for mode, keys in decision["selections"].items():
        signal, weights = decision["signal"], decision["weights"][mode]
        status = "OK"
        if frame is None:
            exact_w, entries = _unavailable(weights)
            status = "ACCOUNT_UNAVAILABLE"
        else:
            try:
                exact_w, entries = prepare_prices(signal, weights, frame)
            except ValueError:
                exact_w, entries = _unavailable(weights)
                status = "INVALID_ACCOUNT_FRAME"
        budgets = {capital: budget_at(exact_w, entries, capital) for capital in CAPITALS}
        holders = {}
        if mode in ("V16", "C16"):
            holders = holding_rows(decision, next_decision, mode, budgets[REFERENCE_CAPITAL]["quantities"],
                                   day, end, holding, holding_status, cache)
        results[mode] = {
            "keys": keys, "status": status, "entries": entries, "budgets": budgets,
            "limit": capital_limit(exact_w, entries), "holders": holders,
        }
    return {"header": header, "modes": results, "status": "OK"}


def budget_rows(record):
    header = record["header"]
    for mode in MODES:
        tested = record["modes"].get(mode)
        for capital in CAPITALS:
            if tested is None:
                yield {
                    **header, "mode": mode, "capital": capital, "selected": None,
                    "priced": None, "unpriced_count": None, "positive": None, "zero": None,
                    "all_prices": False, "all_positive": False, "threshold_status": "UNKNOWN",
                    "lower_bound_exceeds_capital": None, "cash": None, "unpriced": None,
                    "rounding": None, "whole": None, "reason": record["status"],
                }
                continue
            b, limit, keys = tested["budgets"][capital], tested["limit"], tested["keys"]
            priced = sum(tested["entries"][ticker]["price"] is not None for ticker in keys)
            quantities = [b["quantities"][ticker] for ticker in keys]
            positive = sum(q is not None and q > 0 for q in quantities)
            lower = limit["lower_bound"]
            yield {
                **header, "mode": mode, "capital": capital, "selected": len(keys),
                "priced": priced, "unpriced_count": len(keys) - priced, "positive": positive,
                "zero": sum(q == 0 for q in quantities), "all_prices": bool(keys) and priced == len(keys),
                "all_positive": bool(keys) and positive == len(keys), "threshold_status": limit["status"],
                "lower_bound_exceeds_capital": None if lower is None else lower > capital,
                **{name: b[name] for name in ("cash", "unpriced", "rounding", "whole")},
                "reason": tested["status"] if tested["status"] != "OK" else "EMPTY" if not keys else (
                    "NO_S04" if not header["s04"] else "MISSING_PRICE" if priced < len(keys) else (
                        "ZERO_QUANTITY" if positive < len(keys) else "OK"
                    )
                ),
            }


def carry_rows(record):
    for mode in ("V16", "C16"):
        tested = record["modes"].get(mode)
        held = list(tested["holders"].values()) if tested is not None else []
        not_chosen = [r for r in held if r["next_match"] in ("NOT_SELECTED_NEXT", "NO_DATED_CUSIP")]
        yield {
            **record["header"], "mode": mode, "positive": len(held),
            "old_units": sum(r["old_quantity"] is not None for r in held),
            "old_mark": sum(r["old_price"] is not None for r in held),
            "full_old_price_path": sum(r["old_full_price_path"] for r in held),
            "quantity_transfer": sum(r["quantity_ok"] is True for r in held),
            "common_value": sum(r["value_ok"] is not None for r in held),
            "value_agrees": sum(r["value_ok"] is True for r in held),
            "value_conflict": sum(r["value_ok"] is False for r in held),
            "no_new_entry": sum(r["new_entry"] is False for r in held),
            "next_not_selected_or_unmatched": len(not_chosen),
            "old_units_outside_next": sum(r["old_quantity"] is not None for r in not_chosen),
            "common_value_outside_next": sum(r["value_ok"] is not None for r in not_chosen),
            "calendar_gap": sum("GAP" in r["reason"] for r in held),
            "holding_reasons": "|".join(
                f"{reason}={count}" for reason, count in sorted(Counter(r["reason"] for r in held).items())
            ),
            "reason": tested["status"] if tested is not None else record["status"],
        }


def calculate(root):
    signal_reader = iter(frozen_signals(root))
    current = next(signal_reader)
    following_signal = next(signal_reader, None)
    account_reader = iter(dated(root, feed.accounts, feed.CALENDAR[1:]))
    frame = next(account_reader)[1]
    following_frame = next(account_reader, (None, None))[1]
    index = calendar(feed.END)
    rows, carry_table, reasons = [], [], Counter()
    equal_after_s04 = sum_equal_selections = 0
    while current is not None:
        day, decision = current
        next_decision = following_signal[1] if following_signal is not None else None
        result = inspect_date(day, decision, next_decision, frame, following_frame, index)
        rows.extend(budget_rows(result))
        carry_table.extend(carry_rows(result))
        if decision is not None and decision["selections"]["V16"] == decision["selections"]["C16"]:
            sum_equal_selections += 1
            equal_after_s04 += result["header"]["s04"] is True
        for mode, sample in result["modes"].items():
            reasons.update((mode, row["reason"]) for row in sample["holders"].values())
        current = following_signal
        following_signal = next(signal_reader, None)
        frame = following_frame
        following_frame = next(account_reader, (None, None))[1]
    if len(rows) != len(feed.DAYS) * len(MODES) * len(CAPITALS):
        raise ValueError("Неполная сетка дат, правил и капитала")
    return rows, carry_table, reasons, {"equal_s04_selections": equal_after_s04, "equal_selections": sum_equal_selections}
