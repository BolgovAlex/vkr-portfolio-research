"""Сверка сохраненных остатков и условное покрытие двух отдельных выборок."""

from collections import Counter, defaultdict
from datetime import date

from api import UNKNOWN_FIELDS, exact_positive, need, need_fresh_entry


MODELS = ("H", "B", "M")
SCENARIOS = ("OWN", "MAIN", "CTA_FIRST", "MAIN_WITHOUT_ENTRY_PROOF", "CTA_WITHOUT_ENTRY_PROOF")
QUOTE_FIELDS = {"MAIN": "main", "CTA_FIRST": "cta_first"}
MICRO_PER_CENT = 10_000
MICRO_PER_DOLLAR = 1_000_000


def unique(rows, *fields):
    records = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in records:
            raise ValueError(f"Дубликат {fields}: {key}")
        records[key] = row
    return records


def integer(value, *, signed=False):
    if type(value) not in (str, int):
        raise ValueError(f"Некорректное целое: {value!r}")
    value = int(value)
    if value < 0 and not signed:
        raise ValueError(f"Отрицательная величина: {value}")
    return value


def optional_integer(value):
    return None if value in UNKNOWN_FIELDS else integer(value)


def on_date(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value or day > date(2021, 12, 31):
        raise ValueError(f"Дата вне формата или границы R117: {value!r}")
    return value


def phase(prior, current):
    if prior is None or current is None:
        return "UNKNOWN"
    if prior > 0:
        return "HELD" if current else "EXIT"
    return "ENTRY" if current else "ZERO"


def fault(issue, quantity, saved_price, reason, status="UNKNOWN"):
    return dict(issue=issue, position=quantity, saved_price=saved_price,
                reason=reason, status=status)


def status_of(faults):
    if any(item["status"] == "STOP" for item in faults):
        return "STOP"
    return "UNKNOWN" if faults else "OK"


def required_session(sessions, issue, day):
    try:
        return sessions[issue, day]
    except KeyError as exc:
        raise ValueError(f"Нет обязательного ключа session: {(issue, day)}") from exc


def quotes(qty, issue, day, saved_price, sessions, failures, *, fresh=False, carry_unknown=False):
    session = required_session(sessions, issue, day) if qty else {}
    screened = need(qty, session)
    assessed = need_fresh_entry(qty, session) if fresh and screened["reason"] == "SEGMENT_START" else screened
    if (carry_unknown and screened["needed"] is True and
            (screened["main_ready"] is True or screened["cta_ready"] is True)):
        screened = dict(screened, main_ready=None, cta_ready=None, reason="UNIT_CARRY_UNKNOWN")
        assessed = screened
    values = {}
    for name, field in QUOTE_FIELDS.items():
        flag, before = (
            ("main_ready", "MAIN_WITHOUT_ENTRY_PROOF") if name == "MAIN"
            else ("cta_ready", "CTA_WITHOUT_ENTRY_PROOF")
        )
        if screened[flag] is None:
            failures[before].append(fault(issue, qty, saved_price, screened["reason"]))
        if assessed[flag] is None:
            failures[name].append(fault(issue, qty, saved_price, assessed["reason"]))
            values[name] = None
        else:
            values[name] = qty * exact_positive(session[field]) * MICRO_PER_DOLLAR if qty else 0
    return values, screened, assessed, session


def check_order(order):
    held = integer(order["held"])
    sent = integer(order["sent"], signed=True)
    filled = integer(order["filled"], signed=True)
    limit = integer(order["limit_cents"])
    close = integer(order["close_cents"])
    exit_flag = order["required_exit"]
    if not sent or not limit or not close or exit_flag not in ("True", "False"):
        raise ValueError(f"Некорректная запись заявки: {order}")
    valid = (sent >= -held and sent * filled >= 0 and abs(filled) <= abs(sent)
             and (close - limit) * filled <= 0
             and (exit_flag == "False" or sent == filled == -held))
    return held, filled, close, valid


def partition_r68(tables):
    accounts = unique(tables["r68_accounts"], "model", "date")
    lots = unique(tables["r68_lots"], "model", "date", "issue")
    batches = unique(tables["r68_batches"], "model", "execution")
    unique(tables["r68_batches"], "model", "signal")
    orders = unique(tables["r68_orders"], "model", "execution", "issue")
    calendars = {model: sorted(on_date(day) for book, day in accounts if book == model) for model in MODELS}
    if any(not calendar for calendar in calendars.values()) or set(book for book, _ in accounts) != set(MODELS):
        raise ValueError("Ожидались отдельные книги R68 H, B и M")
    preceding = {(book, day): prev for book, dates in calendars.items() for prev, day in zip(dates, dates[1:])}
    orders_by_day = defaultdict(dict)
    for (book, day, issue), row in orders.items():
        batch = batches.get((book, day))
        if batch is None or row["signal"] != batch["signal"]:
            raise ValueError(f"Заявка вне связанной партии: {(book, day, issue)}")
        orders_by_day[book, day][issue] = check_order(row)
    for key, batch in batches.items():
        if preceding.get(key) != batch["signal"] or integer(batch["lines"]) != len(orders_by_day[key]):
            raise ValueError(f"Неполная партия или неверная следующая сессия: {key}")
    lots_by_day = defaultdict(dict)
    for (book, day, issue), row in lots.items():
        if (book, day) not in accounts:
            raise ValueError(f"Остаток без счета: {(book, day, issue)}")
        lots_by_day[book, day][issue] = row
    return accounts, calendars, lots_by_day, orders_by_day, set((book, row["signal"]) for (book, _), row in batches.items())


def saved_lot(row, logged_order, previous):
    if row is None:
        if logged_order and logged_order[:2] == (0, 0) and previous == 0:
            return 0, 0, None
        return None, None, None
    prior = optional_integer(row["prior"])
    current = optional_integer(row["current"])
    close = optional_integer(row["close_cents"])
    if close == 0:
        raise ValueError("Цена сохраненного остатка должна быть положительной")
    return prior, current, close


def lot_failures(issue, previous, prior, current, close, logged_order):
    saved = "KNOWN" if close is not None else "UNKNOWN"
    if logged_order is not None:
        order_held, filled, order_close, valid = logged_order
        if not valid or (prior is not None and order_held != prior) or (close is not None and order_close != close):
            return fault(issue, current, saved, "ORDER_CONFLICT", "STOP")
    else:
        filled = 0
    if prior is None or current is None or previous is None:
        return fault(issue, current, saved, "QUANTITY_UNKNOWN")
    if prior != previous:
        return fault(issue, current, saved, "UNEXPLAINED_CARRY", "STOP")
    if prior + filled != current:
        return fault(issue, current, saved, "UNEXPLAINED_CHANGE", "STOP")
    return None


def analyze_r68(tables, sessions):
    accounts, calendars, lots, orders, signal_dates = partition_r68(tables)
    states, dates_out, lots_out = {}, [], []
    uses = []
    for model, days in calendars.items():
        previous, previous_complete = {}, True
        unit_gaps = set()
        for day in days:
            key = model, day
            current_positions = {}
            phases = Counter()
            issues = lots[key].keys() | orders[key].keys() | {i for i, qty in previous.items() if qty}
            saved_stock = optional_integer(accounts[key]["stock_micro"])
            saved_value = 0
            values = Counter()
            state_faults, stock_faults = [], []
            checks = {name: [] for name in SCENARIOS}
            for issue in sorted(issues, key=int):
                logged_order = orders[key].get(issue)
                prev = previous.get(issue, 0 if previous_complete else None)
                prior, current, close = saved_lot(lots[key].get(issue), logged_order, prev)
                relation = phase(prior, current)
                phases[relation] += 1
                current_positions[issue] = current
                discrepancy = lot_failures(issue, prev, prior, current, close, logged_order)
                if discrepancy is not None:
                    state_faults.append(discrepancy)
                if current is None or (current > 0 and close is None):
                    saved = "KNOWN" if close is not None else "UNKNOWN"
                    reason = "SAVED_QUANTITY_UNKNOWN" if current is None else "SAVED_PRICE_UNKNOWN"
                    stock_faults.append(fault(issue, current, saved, reason))
                elif current and close is not None:
                    saved_value += current * close * MICRO_PER_CENT

                fresh = (relation == "ENTRY" and discrepancy is None and logged_order is not None
                         and close is not None and previous_complete)
                mark = "KNOWN" if close is not None else "UNKNOWN" if current != 0 else ""
                quote_values, screened, assessed, source = quotes(
                    current, issue, day, mark, sessions, checks,
                    fresh=fresh, carry_unknown=issue in unit_gaps and not fresh,
                )
                if current == 0:
                    unit_gaps.discard(issue)
                elif assessed["reason"] in ("OUTSIDE", "UNIT_UNKNOWN", "SEGMENT_START", "UNIT_CARRY_UNKNOWN"):
                    unit_gaps.add(issue)
                values.update({name: value for name, value in quote_values.items() if value is not None})
                if current:
                    uses.append(dict(model=model, date=day, issue=issue, main=assessed["main_ready"],
                                     cta=assessed["cta_ready"], old_1=source["old_1"], old_2=source["old_2"],
                                     main_price=source["main"], cta_price=source["cta_first"],
                                     saved_cents=close, quantity=current,
                                     new_start=screened["reason"] == "SEGMENT_START" and
                                     (assessed["main_ready"] is True or assessed["cta_ready"] is True)))
                lots_out.append(dict(model=model, date=day, issue=issue, previous=prev, prior=prior,
                                     current=current, phase=relation, filled=logged_order[1] if logged_order else 0,
                                     status=discrepancy["status"] if discrepancy else "OK",
                                     quantity_reason=discrepancy["reason"] if discrepancy else "",
                                     baseline_cents=close if current != 0 else "",
                                     main_ready=assessed["main_ready"], cta_ready=assessed["cta_ready"],
                                     unit_screen=screened["reason"], quote_reason=assessed["reason"]))

            reconstructed = saved_value if not stock_faults else None
            if saved_stock is None:
                stock_faults.append(fault("", "", "UNKNOWN", "SAVED_STOCK_UNKNOWN"))
            elif reconstructed is not None and saved_stock != reconstructed:
                stock_faults.append(fault("", "", "KNOWN", "STOCK_MISMATCH", "STOP"))
            checks["OWN"].extend(stock_faults)
            stock_conflicts = [item for item in stock_faults if item["status"] == "STOP"]
            for name in SCENARIOS:
                checks[name].extend(state_faults)
                if name != "OWN":
                    checks[name].extend(stock_conflicts)
            # Достоверность нулевого остатка требует полной оценки и сверенной истории строки
            states[key] = dict(positions=current_positions, complete=not (state_faults or stock_faults),
                               checks=checks, active=bool(phases["ENTRY"] + phases["HELD"]))
            previous, previous_complete = current_positions, not stock_faults
            dates_out.append(dict(model=model, date=day, held=phases["HELD"], entry=phases["ENTRY"],
                                  exit=phases["EXIT"], zero=phases["ZERO"], unknown_phase=phases["UNKNOWN"],
                                  quantity_status=status_of(state_faults), stock_status=status_of(stock_faults),
                                  stock_micro=saved_stock, reconstructed_micro=reconstructed,
                                  main_status=status_of(checks["MAIN"]), cta_status=status_of(checks["CTA_FIRST"]),
                                  main_stock_micro=values["MAIN"] if not checks["MAIN"] else None,
                                  cta_stock_micro=values["CTA_FIRST"] if not checks["CTA_FIRST"] else None))
    return states, signal_dates, dates_out, lots_out, uses


def analyze_r70(tables, sessions):
    daily = unique(tables["r70_daily"], "year", "model", "date")
    signals = unique(tables["r70_signals"], "year", "model", "signal")
    positions = unique(tables["r70_positions"], "year", "model", "signal", "issue")
    by_signal = defaultdict(dict)
    for (year, model, day, issue), row in positions.items():
        if (year, model, day) not in signals:
            raise ValueError(f"Позиция вне сигнала: {(year, model, day, issue)}")
        by_signal[year, model, day][issue] = optional_integer(row["position"])
    states, rows_out, uses = {}, [], []
    for year, model, day in sorted(signals):
        if year not in ("2019", "2020", "2021") or model not in MODELS:
            raise ValueError(f"Незаявленная книга R70: {(year, model)}")
        key = year, model, on_date(day)
        line = daily.get(key)
        expected = optional_integer(line["position_count"]) if line else None
        positions = by_signal[key]
        count = sum(qty is not None and qty > 0 for qty in positions.values())
        complete = expected == count and None not in positions.values()
        checks = {name: [] for name in SCENARIOS}
        for issue, qty in sorted(positions.items(), key=lambda item: int(item[0])):
            if qty == 0:
                continue
            _, _, assessed, source = quotes(qty, issue, day, "UNKNOWN", sessions, checks)
            checks["OWN"].append(fault(issue, qty, "UNKNOWN", "NO_SAVED_SIGNAL_PRICE"))
            if qty:
                uses.append(dict(year=year, model=model, signal=day, issue=issue,
                                 main=assessed["main_ready"], cta=assessed["cta_ready"],
                                 old_1=source["old_1"], old_2=source["old_2"],
                                 main_price=source["main"], cta_price=source["cta_first"]))
        if not complete:
            for failures in checks.values():
                failures.append(fault("", None, "", "SIGNAL_COMPOSITION_UNKNOWN"))
        states[key] = dict(positions=positions, complete=complete, checks=checks,
                           active=count > 0 or bool(expected))
        rows_out.append(dict(year=year, model=model, signal=day, expected_positive=expected,
                             observed_positive=count, composition_status="OK" if complete else "UNKNOWN",
                             own_status=status_of(checks["OWN"]), main_status=status_of(checks["MAIN"]),
                             cta_status=status_of(checks["CTA_FIRST"])))
    return states, rows_out, uses


def outside_positions(sessions, r68, signals68, r70):
    result = []
    for (issue, day), source in sorted(sessions.items(), key=lambda item: (item[0][1], int(item[0][0]))):
        if source["reason"] != "OUTSIDE":
            continue
        observations = [("R68", "2020", model, r68[model, when])
                        for model, when in sorted(signals68) if when == day]
        observations += [("R70", year, model, state) for (year, model, signal), state in r70.items() if signal == day]
        for version, year, model, state in observations:
            qty = state["positions"].get(issue, 0 if state["complete"] else None)
            result.append(dict(version=version, year=year, model=model, signal=day, issue=issue,
                               prior_position=qty, needed=need(qty, source)["needed"],
                               daily_path="OUTSIDE", saved_signal_price="UNKNOWN"))
    return result


def compare_coverage(groups):
    coverage, first_limits = [], []
    for version, year, books in groups:
        for model_group in (*MODELS, "ALL"):
            models = MODELS if model_group == "ALL" else (model_group,)
            dates = sorted({day for model in models for day in books[model]})
            for name in SCENARIOS:
                active_dates = covered = active_covered = prefix = 0
                first = None
                for day in dates:
                    failures = []
                    active = False
                    for model in models:
                        point = books[model].get(day)
                        if point is None:
                            failures.append(dict(model=model, **fault("", None, "", "NO_SNAPSHOT")))
                        else:
                            active |= point["active"]
                            failures.extend(dict(model=model, **item) for item in point["checks"][name])
                    active_dates += int(active)
                    if failures:
                        if first is None:
                            first = day
                            first_limits.extend(dict(version=version, year=year, group=model_group,
                                                     scenario=name, date=day, **item) for item in failures)
                    else:
                        covered += 1
                        active_covered += int(active)
                        prefix += int(first is None)
                coverage.append(dict(version=version, year=year, group=model_group, scenario=name,
                                     snapshots=len(dates), active_snapshots=active_dates, covered=covered,
                                     covered_active=active_covered, prefix=prefix,
                                     prefix_end=dates[prefix - 1] if prefix else "",
                                     first_limit=first or ""))
    return coverage, first_limits


def measure_uses(rows, day_field):
    keys = {(row["issue"], row[day_field]) for row in rows}
    return dict(uses=len(rows), distinct_issue_dates=len(keys),
                main_ready=sum(row["main"] is True for row in rows),
                cta_ready=sum(row["cta"] is True for row in rows),
                cta_only=sum(row["main"] is None and row["cta"] is True for row in rows),
                main_only=sum(row["cta"] is None and row["main"] is True for row in rows),
                old_1_observed=sum(row["old_1"] not in UNKNOWN_FIELDS for row in rows),
                old_2_observed=sum(row["old_2"] not in UNKNOWN_FIELDS for row in rows),
                old_1_old_2_disagree=sum(row["old_1"] not in UNKNOWN_FIELDS and row["old_2"] not in UNKNOWN_FIELDS and
                                       exact_positive(row["old_1"]) != exact_positive(row["old_2"]) for row in rows),
                main_cta_disagree=sum(row["main"] is True and row["cta"] is True and
                                      exact_positive(row["main_price"]) != exact_positive(row["cta_price"])
                                      for row in rows))


def analyze(tables):
    sessions = unique(tables["session"], "issue", "date")
    for _, day in sessions:
        on_date(day)
    r68, signals68, out68, lots68, uses68 = analyze_r68(tables, sessions)
    r70, out70, uses70 = analyze_r70(tables, sessions)
    groups = [("R68", "2020", {model: {day: v for (book, day), v in r68.items() if book == model} for model in MODELS})]
    for year in sorted({year for year, _, _ in r70}):
        groups.append(("R70", year, {model: {day: v for (y, book, day), v in r70.items()
                                            if (y, book) == (year, model)} for model in MODELS}))
    outside = outside_positions(sessions, r68, signals68, r70)
    coverage, limits = compare_coverage(groups)
    fresh_entries = [row for row in uses68 if row["new_start"]]
    return dict(r68_dates=out68, r68_positions=lots68, r70_signals=out70, outside_signals=outside,
                coverage=coverage, first_limits=limits, uses68=uses68, uses70=uses70, fresh_entries=fresh_entries)
