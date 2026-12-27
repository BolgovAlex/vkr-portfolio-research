"""Проверка условных ценовых ключей на календаре без состояния счета"""

from bisect import bisect_left
from collections import defaultdict


KEY = ("signal", "date", "security_id")
REGIMES = ("0", "1", "2")
MODELS = ("H", "B", "M")
PRICE_FIELDS = ("source_cents", "m0_cents", "m1_cents", "m2_cents")


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def key_of(row):
    return tuple(row[k] for k in KEY)


def index(rows, name, key=key_of):
    result = {}
    for row in rows:
        item = key(row)
        require(item not in result, (name, "duplicate", item))
        result[item] = row
    return result


def verify_calendar(windows, sessions, slots):
    by_signal = index(windows, "windows", lambda r: r["signal"])
    owner = index(sessions, "sessions", lambda r: r["date"])
    days = list(owner)
    require(len(by_signal) == 12 and len(days) == 252 and days == sorted(days), "window count and session order")
    require((next(iter(by_signal)), days[-1]) == ("2019-12-31", "2020-12-30"), "endpoints")
    by_window = defaultdict(list)
    for day, row in owner.items():
        by_window[row["signal"]].append(day)
    require(by_window.keys() == by_signal.keys(), "session signals")
    require(list(by_signal)[1:] == [w["end"] for w in windows[:-1]], "window joins")
    for signal, group in by_window.items():
        w = by_signal[signal]
        require(signal < group[0] and (group[0], group[-1], len(group)) == (w["execution"], w["end"], int(w["sessions"])),
                ("window dates", signal))

    slot_index = index(slots, "slots", lambda r: (r["regime"], r["stage"], r["model"], r["window"]))
    require(len(slots) == 126 and [int(r["slot"]) for r in slots] == list(range(1, 127)), "slot numbers")
    require(all(r["authorization"] == "NOT_GRANTED" for r in slots), "slot admission")
    for regime in REGIMES:
        for model in MODELS:
            for i, window in enumerate(windows, 1):
                year = slot_index.get((regime, "year", model, str(i)))
                require(year and all(year[p] == window[p] for p in ("signal", "execution", "end"))
                        and year["transitions"] == window["sessions"], (regime, model, i, "year window"))
            first = slot_index.get((regime, "prefix", model, "1"))
            second = slot_index.get((regime, "prefix", model, "2"))
            require(first and all(first[p] == windows[0][p] for p in ("signal", "execution", "end"))
                    and first["transitions"] == "21", (regime, model, "first prefix window"))
            require(second and (second["signal"], second["execution"], second["end"], second["transitions"]) ==
                    (windows[1]["signal"], windows[1]["execution"], windows[1]["execution"], "1"),
                    (regime, model, "second prefix window"))
    prefix_end = windows[1]["execution"]
    return by_signal, owner, days, prefix_end


def static_pairs(windows, sessions, slots, event_rows, coverage_rows, layout_closes, proposals, price_rows):
    signals, owner, days, prefix_end = verify_calendar(windows, sessions, slots)
    events = index(event_rows, "events")
    coverage = index(coverage_rows, "coverage")
    projection = index(layout_closes, "layout close")
    proposed = index(proposals, "proposals")
    prices = index(price_rows, "prices", lambda row: (row["phase"], *key_of(row)))
    conditional_keys = {key[1:] for key in prices if key[0] == "conditional_close"}
    require(len(proposed) == 3 and proposed.keys() == conditional_keys, "conditional key set")
    output = []
    for key, proposal in sorted(proposed.items(), key=lambda entry: entry[0][1]):
        signal, day, sid = key
        require(day in owner and owner[day]["signal"] == signal and signal < day, (key, "origin window"))
        require(prefix_end < day and day not in signals and day != signals[signal]["execution"], (key, "origin phase"))
        require(key in events and key in coverage and key in projection and ("close", *key) in prices, (key, "source keys"))
        e, coverage_row, nominal = events[key], coverage[key], projection[key]
        require((coverage_row["event_rows"], coverage_row["source_observation"]) == ("1", "REPORTED"), (key, "coverage"))
        require((e["event_type"], e["cash_failure"], e["basis_failure"], e["usability"], e["scheduled_date"]) ==
                ("dividends", "True", "False", "STOP", ""), (key, "event source"))
        require((nominal["cash_failure"], nominal["basis_failure"], nominal["admissible"]) == ("true", "false", "UNKNOWN"),
                (key, "close source"))
        ordinary, conditional = (prices[phase, *key] for phase in ("close", "conditional_close"))
        require(ordinary["status"] == "UNKNOWN" and all(ordinary[f] == "" for f in PRICE_FIELDS), (key, "ordinary close"))
        require(("execution", *key) not in prices and ("signal", *key) not in prices, (key, "other price phases"))
        require(conditional["status"] == "SCENARIO_ONLY" and
                all(conditional[f].isascii() and conditional[f].isdecimal() and int(conditional[f]) > 0 for f in PRICE_FIELDS),
                (key, "conditional close fields"))

        scheduled = proposal["scheduled"]
        require(proposal["scenario"] == "PLAN_CLOSE_3" and scheduled >= day, (key, "conditional terms"))
        p = bisect_left(days, scheduled)
        payment = days[p] if p < len(days) else None
        payment_signal = owner[payment]["signal"] if payment is not None else None
        if payment is None:
            timing = "AFTER_HORIZON"
        elif payment_signal != signal:
            timing = "NEXT_WINDOW"
        else:
            timing = "ORIGIN_WINDOW"
        for regime in REGIMES:
            output.append(dict(scope="STATIC_KEYS_ONLY", signal=signal, event_date=day, security_id=sid, regime=regime,
                               window_execution=signals[signal]["execution"], window_end=signals[signal]["end"],
                               event_source_status=e["usability"], ordinary_phase="close", ordinary_status=ordinary["status"],
                               proposal_phase="conditional_close", proposal_status=conditional["status"],
                               proposed_cents=int(conditional[f"m{regime}_cents"]), dependence_date_if_needed=day,
                               scheduled=scheduled, model_payment_close=payment, payment_window_signal=payment_signal,
                               payment_on_execution_day=bool(payment_signal and payment == signals[payment_signal]["execution"]),
                               timing=timing, prefix_uses_event=False, repeated_read_creates_new_right=False,
                               projection_key_status="OK", raw_fingerprints_status="UNKNOWN", annual_admission="NOT_GRANTED"))
    return output, dict(slots=len(slots), prefix_slots=18, year_slots=108, sessions=len(days), signals=len(signals),
                        first_signal=next(iter(signals)), prefix_end=prefix_end, end=days[-1], proposal_keys=len(proposed),
                        regime_pairs=len(output), annual_admission="NOT_GRANTED")
