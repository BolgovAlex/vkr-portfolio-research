"""Статическая достижимость зависимости от прав без формирования заявок"""

from collections import Counter, defaultdict

START, END = "2019-12-31", "2020-12-30"
NONE = "NONE"
UNKNOWN = "UNKNOWN"


def group(rows, name):
    result = defaultdict(list)
    for row in rows:
        result[row[name]].append(row)
    return result


def chronology(windows, sessions, universe, rules):
    links = group(windows, "signal")
    calendar, names = group(sessions, "signal"), group(universe, "signal")
    signals = list(links)
    expected = set(signals)
    rules.require(len(windows) == len(signals) == 12 and len(sessions) == 252 and len(universe) == 490
                  and expected == calendar.keys() == names.keys(), "calendar", "GRID_MISMATCH")
    rules.require(signals == sorted(signals) and signals[0] == START and windows[-1]["end"] == END,
                  "calendar", "INVALID_HORIZON")
    days = [row["date"] for row in sessions]
    rules.require(days == sorted(set(days)), "calendar", "UNORDERED_SESSIONS")
    active = {}
    previous = {}
    for i, win in enumerate(windows):
        signal = win["signal"]
        previous[signal] = windows[i-1]["signal"] if i else None
        dates = [r["date"] for r in calendar[signal]]
        roster = names[signal]
        rules.require((not i or windows[i-1]["end"] == signal) and signal < dates[0] == win["execution"]
                      and dates[-1] == win["end"] and len(dates) == int(win["sessions"]), signal, "WINDOW_BOUNDARY")
        rules.require(len({r["security_id"] for r in roster}) == len(roster) == int(win["known"])
                      and all(r["active"] in ("0", "1") for r in roster), signal, "UNIVERSE_BOUNDARY")
        active[signal] = {r["security_id"] for r in roster if r["active"] == "1"}
        rules.require(len(active[signal]) == int(win["active"]) == 16, signal, "ACTIVE_COUNT")
    return days, names, active, previous


def classify(event, windows, active, previous):
    signal, day, sid = (event[name] for name in ("signal", "date", "security_id"))
    here = next(win for win in windows if win["signal"] == signal)
    prior = [win["signal"] for win in windows if win["signal"] < signal and sid in active[win["signal"]]]
    current_active = sid in active[signal]
    same_day = day == here["execution"]
    previous_signal = previous[signal]
    previous_active = previous_signal is not None and sid in active[previous_signal]
    strict = previous_active if same_day else current_active
    tolerant = bool(prior) or (current_active and not same_day)
    exits = [win["execution"] for win in windows if prior and prior[-1] < win["signal"] <= signal
             and sid not in active[win["signal"]] and win["execution"] < day]
    if same_day:
        strict_reason = "PREVIOUS_WINDOW_POSITION_POSSIBLE" if strict else "ZERO_BEFORE_PURCHASE"
    else:
        strict_reason = "CURRENT_ACTIVE_POSITION_POSSIBLE" if strict else "ZERO_AFTER_EXIT_IF_REACHED"
    return dict(active=current_active, prior_active=bool(prior), active_immediately_before=previous_active,
                last_active_before_signal=prior[-1] if prior else NONE, execution=here["execution"],
                same_day_as_execution=same_day, same_day_new_buy_receives_right=False,
                current_purchase_could_already_be_held=current_active and not same_day,
                past_exit_opportunities=len(exits), past_exit_dates=" ".join(exits) or NONE,
                strict_e_possible=strict, strict_e_if_reached=strict_reason,
                strict_e_quantity=UNKNOWN if strict else 0,
                e_possible_with_carried_exit=tolerant, e_quantity_with_carried_exit=UNKNOWN if tolerant else 0,
                c_possible=False, c_quantity=0)


def analyze(windows, sessions, universe, coverage, events, scenario_keys, adapter):
    """Сверить полный календарь и разделить строгий допуск и остаток после отказа"""
    rules = adapter.rules
    days, names, active, previous = chronology(windows, sessions, universe, rules)
    by_day, event_by_day = group(coverage, "date"), group(events, "date")
    rules.require(by_day.keys() == set(days) and event_by_day.keys() <= set(days), "calendar", "ROW_OUTSIDE_DATED_SLICES")
    action_days, records, unresolved = [], [], []
    for session in sessions:
        day, signal = session["date"], session["signal"]
        data = adapter.action_slice(signal, day, names[signal], by_day[day], event_by_day.get(day, []))
        if "status" in data:
            issue = data["issues"][0]
            raise rules.ContractError(data["status"], issue["key"], issue["reason"])
        counts = Counter()
        for event in data["events"]:
            rate = rules.event_terms(event)
            origin, sid = event["date"], event["security_id"]
            form = "BASIS" if rate.reason == "UNRESOLVED_BASIS" else "SUPPORTED" if rate.status == "OK" else "CASH"
            counts[form] += 1
            shape = classify(event, windows, active, previous)
            key = signal, origin, sid
            scenario_key = "/".join(key) if key in scenario_keys else NONE
            row = dict(signal=signal, date=origin, security_id=sid, symbol=event["source_symbol"], kind=form,
                       active=shape["active"], prior_active=shape["prior_active"], scenario_key=scenario_key,
                       **{k: v for k, v in shape.items() if k not in ("active", "prior_active")},
                       terms_status=rate.status, terms_reason=rate.reason, per_share_micro=(
                           rate.per_share_micro if rate.status == "OK" else UNKNOWN),
                       planned_date=rate.planned or UNKNOWN,
                       unit_boundary="UNRESOLVED_IF_HELD" if form == "BASIS" else "CASH_TERMS",
                       actual_spendability=UNKNOWN)
            records.append(row)
            if form != "SUPPORTED":
                unresolved.append(row)
                counts["strict_if_reached"] += shape["strict_e_possible"]
                counts["possible_with_carry"] += shape["e_possible_with_carried_exit"]
        action_days.append(dict(signal=signal, date=day, known=len(data["coverage"]), raw_events=len(data["events"]),
                                no_source_row=len(data["coverage"]) - len(data["events"]), supported=counts["SUPPORTED"],
                                unknown_cash=counts["CASH"], unknown_basis=counts["BASIS"],
                                unresolved_e_strict_if_reached=counts["strict_if_reached"],
                                unresolved_e_with_carried_exit=counts["possible_with_carry"], unresolved_c=0))
    actual_keys = {(r["signal"], r["date"], r["security_id"]) for r in unresolved if r["scenario_key"] != NONE}
    rules.require(actual_keys == scenario_keys, "scenario_keys", "SCENARIO_NOT_LINKED_TO_UNRESOLVED_EVENT")
    return action_days, records, unresolved
