"""Условные границы для повторных попыток выхода без подачи заявок"""

import csv
import hashlib
import io
from datetime import date, datetime, timezone
from fractions import Fraction


EXITS = "research/hq_reviews/r31/inputs/exits.csv"
EVENTS = "research/hq_reviews/r31/inputs/events.csv"
CARRY = "research/hq_reviews/r26/inputs/carry.csv"
MARKS = "research/hq_reviews/r25/results/sol_1/output/marks.csv"
CLOSES = "research/hq_reviews/r25/results/terra_a/closes.csv"
SESSIONS = "research/hq_reviews/r25/inputs/sessions.csv"
UNIVERSE = "research/hq_reviews/r25/inputs/universe.csv"
WINDOWS = "research/hq_reviews/r25/inputs/windows.csv"
PRICES = "research/hq_reviews/r30/results/terra_a/output/prices.csv"
PINS = {
    EXITS: "c679c7b555a6692a94aaac597596cc05b7d95a314c7535073372dfd5c67164fa",
    EVENTS: "ef8dd27440688922a7d3287eea98da129e14ede54015a9e3b3256a2e6f5f25fa",
    CARRY: "90baf273ab0deb76ec79cb3ed82125fe046f9e8b03e21aef71bc41e7017df5de",
    MARKS: "5dd1d3919ec2fd43073d17f4f10ed49443ba1f8cd63fbf1e86f893a5569314d0",
    CLOSES: "5d125888cf9cb727b0d84f33106d3b5416eae9c406d614465da19479f87c657d",
    SESSIONS: "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b",
    UNIVERSE: "07316f2db0fd99e5665af3087a6ba930dc42e03f62eb1a5936359d5dac99bdf6",
    WINDOWS: "a5c8444af90bb1e44559f5d6c3e30a7763cd05907ef167ea607e8c8a8a998b28",
    PRICES: "8667fc47826138850c0294e6e09560de51d2fe9bc2bc04037a049d2061f95454",
}
FIELDS = (
    "record_type", "event_signal", "event_date", "security_id", "symbol", "event_rule",
    "source_price_status", "source_event_status", "authorization", "exit_signal", "exit_date",
    "active_break_signal", "attempt_signal", "attempt_date", "mark_status", "price_status",
    "mark_usd", "price_usd", "limit_cents", "last_full_bp", "first_not_full_bp",
    "price_at_last_full", "price_at_first_not_full", "known_attempts", "unknown_attempts",
    "all_last_full_bp", "all_first_not_proven_bp", "all_binding_signal", "all_binding_date",
    "all_price_at_last_full", "all_price_at_first_not_proven", "at_zero_bp", "at_first_not_proven",
    "scope", "reason", "last_accepted_date",
)
CASE_FIELDS = ("case", "scope", "authorization", "initial_quantity", "filled_quantity", "external_arrival",
               "modeled_residual", "conclusion", "reason")
PRICE_KEY = ("signal", "date", "security_id")


class Stop(ValueError):
    """Остановка с ключом, причиной и действием"""

    def __init__(self, reason, *, key=None, action="sensitivity"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _require(condition, reason, *, key=None, action="sensitivity"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def _csv(raw, label):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        _require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
                 label + ": invalid header", action="verify_source")
        result = list(reader)
        _require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in result),
                 label + ": malformed row", action="verify_source")
        return result
    except (UnicodeError, csv.Error) as error:
        raise Stop(label + ": malformed CSV", action="verify_source") from error


def _index(rows, fields, label):
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields)
        except KeyError as error:
            raise Stop(label + ": missing key field", action="verify_source") from error
        _require(all(isinstance(value, str) and value and value == value.strip() for value in key),
                 label + ": invalid key", action="verify_source")
        _require(key not in result, label + ": duplicate key", key=dict(zip(fields, key)), action="verify_source")
        result[key] = row
    return result


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("noncanonical")
        return parsed
    except (TypeError, ValueError) as error:
        raise Stop("invalid date", action="verify_date") from error


def _exact(value, *, positive=False):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise Stop("missing or inexact number", action="verify_number")
    try:
        number = Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop("invalid exact number", action="verify_number") from error
    if (positive and number <= 0) or (not positive and number < 0):
        raise Stop("invalid price or limit", action="verify_number")
    return number


def sell_limit_cents(mark):
    """Продажа имеет лимит ceil(0.95 * mark * 100) центов"""
    value = _exact(mark, positive=True) * 95
    return -(-value.numerator // value.denominator)


def reduced_price(close, bp):
    """Сохранить точную дробь без округления на всей целочисленной сетке"""
    if type(bp) is not int or not 0 <= bp <= 10000:
        raise Stop("basis points outside integer grid", action="verify_stress")
    return _exact(close, positive=True) * Fraction(10000 - bp, 10000)


def boundary(close, limit_cents):
    """Последняя исполнимая и следующая недоказуемая точка на сетке"""
    price = _exact(close, positive=True)
    if type(limit_cents) is not int or limit_cents < 0:
        raise Stop("invalid limit cents", action="verify_number")
    limit = Fraction(limit_cents, 100)
    if price < limit:
        last = -1
    else:
        last = min(9999, int(10000 * (price - limit) // price))
    first = last + 1
    return {"last_full_bp": last, "first_not_full_bp": first,
            "price_at_last_full": "" if last < 0 else str(reduced_price(price, last)),
            "price_at_first_not_full": str(reduced_price(price, first))}


def outcome(attempts, bp):
    """Известный полный выход снимает потребность, неизвестная попытка остается UNKNOWN"""
    if type(bp) is not int or not 0 <= bp <= 10000:
        raise Stop("basis points outside integer grid", action="verify_stress")
    unknown = False
    for item in attempts:
        if item["status"] == "UNKNOWN":
            unknown = True
        elif item["status"] == "AVAILABLE":
            price = reduced_price(item["price_usd"], bp)
            if price > 0 and price >= Fraction(item["limit_cents"], 100):
                return "CONDITIONAL_ZERO"
        else:
            raise Stop("invalid attempt status", action="verify_attempt")
    return "UNKNOWN" if unknown or not attempts else "NO_EXIT_PROOF"


def _read_sources(read):
    data = {}
    for path, digest in PINS.items():
        raw = read(path)
        _require(isinstance(raw, bytes) and hashlib.sha256(raw).hexdigest() == digest,
                 "input SHA mismatch", key={"path": path}, action="verify_source")
        data[path] = _csv(raw, path)
    return data


def _grid(data):
    carry = _index(data[CARRY], ("signal", "security_id"), "carry")
    marks = _index(data[MARKS], ("signal", "security_id"), "marks")
    universe = _index(data[UNIVERSE], ("signal", "security_id"), "universe")
    closes = _index(data[CLOSES], PRICE_KEY, "closes")
    windows = _index(data[WINDOWS], ("signal",), "windows")
    sessions = _index(data[SESSIONS], ("signal", "date"), "sessions")
    prices = _index(data[PRICES], PRICE_KEY, "prices")
    _require(len(carry) == len(marks) == len(universe) == 490 and set(carry) == set(marks) == set(universe),
             "signal grid coverage differs", action="verify_grid")
    _require(len(closes) == 10319 and len(windows) == 12 and len(sessions) == 252,
             "calendar or price coverage differs", action="verify_grid")
    _require(len(prices) == 43 and {key for key, row in closes.items() if row["admissible"] == "UNKNOWN"} == set(prices),
             "UNKNOWN price keys differ", action="verify_grid")
    _require(all(row["price_status"] == "UNKNOWN" and row["authorization"] == "NONE" for row in prices.values()),
             "UNKNOWN price status changed", action="verify_grid")
    for (signal, security), row in carry.items():
        key = {"signal": signal, "security_id": security}
        _require(date(2019, 12, 31) <= _date(signal) <= date(2020, 12, 30), "signal outside development", key=key)
        mark = marks[(signal, security)]
        day = row["first_close_date"]
        _require((signal,) in windows and row["active"] == mark["active"] == universe[(signal, security)]["active"]
                 and row["active"] in ("0", "1"), "grid activity differs", key=key, action="verify_grid")
        _require(day == windows[(signal,)]["execution"] == mark["next_session"] == mark["source_next_session"]
                 and (signal, day) in sessions and (signal, day, security) in closes,
                 "first session differs", key=key, action="verify_calendar")
        available = sorted(d for s, d in sessions if s == signal)
        _require(available and available[0] == day, "first session is not earliest", key=key, action="verify_calendar")
    return carry, marks, closes, windows, prices


def attempt(carry_row, mark, close):
    """Вернуть доступную или неизвестную попытку с ее собственным лимитом"""
    key = {"signal": carry_row.get("signal", ""), "security_id": carry_row.get("security_id", "")}
    _require(carry_row.get("active") == "0", "attempt during active signal", key=key, action="verify_attempt")
    result = {"signal": key["signal"], "date": carry_row.get("first_close_date", ""), "status": "UNKNOWN",
              "mark_status": "UNKNOWN", "price_status": "UNKNOWN", "mark_usd": "", "price_usd": "",
              "limit_cents": "", "reason": "", "last_full_bp": "", "first_not_full_bp": "",
              "price_at_last_full": "", "price_at_first_not_full": ""}
    _date(result["signal"])
    _date(result["date"])
    _require(_date(result["signal"]) < _date(result["date"]), "attempt date not after signal", key=key)
    if mark is not None:
        _require((mark.get("signal"), mark.get("security_id"), mark.get("active"), mark.get("next_session")) ==
                 (key["signal"], key["security_id"], "0", result["date"]), "mark key differs", key=key, action="verify_mark")
        if mark.get("nominal_mark_admitted") == "1":
            _require(mark.get("admission") == "CONDITIONAL" and mark.get("mark_status") == "conditional_nominal_close",
                     "contradictory admitted mark", key=key, action="verify_mark")
            try:
                stamp = datetime.fromisoformat(mark["signal_at_utc"].replace("Z", "+00:00"))
            except (KeyError, AttributeError, ValueError, TypeError) as error:
                raise Stop("invalid signal timestamp", key=key, action="verify_mark") from error
            _require(stamp.utcoffset() is not None and stamp.astimezone(timezone.utc).isoformat() ==
                     result["signal"] + "T23:00:00+00:00", "mark was not known at signal", key=key, action="verify_mark")
            try:
                _exact(mark["mark_usd"], positive=True)
            except (KeyError, Stop) as error:
                raise Stop("invalid signal mark", key=key, action="verify_mark") from error
            result.update(mark_status="CONDITIONAL", mark_usd=mark["mark_usd"])
        else:
            _require(mark.get("nominal_mark_admitted") == "0", "invalid mark admission", key=key, action="verify_mark")
    if close is not None:
        _require((close.get("signal"), close.get("security_id"), close.get("date")) ==
                 (key["signal"], key["security_id"], result["date"]), "close key differs", key=key, action="verify_price")
        if close.get("admissible") == "OK":
            try:
                valid_factor = _exact(close.get("share_factor_from_anchor"), positive=True) == 1
                same_price = (_exact(close.get("source_close_usd"), positive=True) ==
                              _exact(close.get("admissible_close_usd"), positive=True))
            except Stop as error:
                raise Stop("invalid admitted price or factor", key=key, action="verify_price") from error
            _require(close.get("source_status") == "conditional_nominal_vendor_close" and close.get("unit") == "USD"
                     and close.get("cash_failure") == "false" and close.get("basis_failure") == "false" and valid_factor,
                     "contradictory admitted price", key=key, action="verify_price")
            _require(same_price, "source and admitted close differ", key=key, action="verify_price")
            result.update(price_status="CONDITIONAL", price_usd=close["admissible_close_usd"])
        else:
            _require(close.get("admissible") == "UNKNOWN" and not close.get("admissible_close_usd"),
                     "invalid price status", key=key, action="verify_price")
    if result["mark_status"] != "CONDITIONAL" or result["price_status"] != "CONDITIONAL":
        result["reason"] = "MARK_OR_FIRST_CLOSE_UNKNOWN"
        return result
    cents = sell_limit_cents(result["mark_usd"])
    result.update(status="AVAILABLE", limit_cents=cents, reason="FULL_EXIT_ONLY_IF_HELD_AND_SUBMITTED",
                  **boundary(result["price_usd"], cents))
    return result


def _event_base(event):
    return {"record_type": "EVENT", "event_signal": event["signal"], "event_date": event["date"],
            "security_id": event["security_id"], "symbol": event["symbol"], "event_rule": event["rule"],
            "source_price_status": event["source_price"], "source_event_status": event["source_event"],
            "authorization": "NOT_GRANTED", "scope": "TEST_ONLY", "last_accepted_date": "UNKNOWN"}


def _all_bounds(attempts):
    available = [row for row in attempts if row["status"] == "AVAILABLE"]
    unknown = len(attempts) - len(available)
    result = {"known_attempts": len(available), "unknown_attempts": unknown, "all_last_full_bp": "",
              "all_first_not_proven_bp": "", "all_binding_signal": "", "all_binding_date": "",
              "all_price_at_last_full": "", "all_price_at_first_not_proven": "",
              "at_zero_bp": outcome(attempts, 0), "at_first_not_proven": "UNKNOWN"}
    if available:
        best = max(available, key=lambda row: row["last_full_bp"])
        last, first = best["last_full_bp"], best["first_not_full_bp"]
        result.update(all_last_full_bp=last, all_first_not_proven_bp=first,
                      all_binding_signal=best["signal"], all_binding_date=best["date"],
                      all_price_at_last_full=best["price_at_last_full"],
                      all_price_at_first_not_proven=best["price_at_first_not_full"],
                      at_first_not_proven=outcome(attempts, first))
    return result


def before_event(timeline, event_date):
    """Включить лишь неактивные первые сессии строго до даты события"""
    target = _date(event_date)
    result = []
    for row in timeline:
        _require(row.get("active") in ("0", "1"), "invalid active flag", action="verify_attempt")
        first = _date(row.get("first_close_date"))
        if row["active"] == "0" and first < target:
            result.append(row)
    return result


def _calculate(data):
    carry, marks, closes, windows, prices = _grid(data)
    exits = _index(data[EXITS], ("signal", "execution", "security_id"), "exit keys")
    events = _index(data[EVENTS], PRICE_KEY, "events")
    _require(len(exits) == 5 and len(events) == 14 and len({key[2] for key in exits}) == 5,
             "exit or event coverage differs", action="verify_source")
    output = []
    for (signal, day, security), event in sorted(events.items()):
        key = {"signal": signal, "date": day, "security_id": security}
        _require(date(2019, 12, 31) <= _date(signal) < _date(day) <= date(2020, 12, 30),
                 "event outside development", key=key, action="verify_event")
        _require((signal, security) in carry and (signal, day, security) in prices,
                 "event missing from grid or unknown prices", key=key, action="verify_event")
        src = prices[(signal, day, security)]
        _require(event["source_price"] == src["price_status"] == "UNKNOWN" and
                 event["source_event"] == src["event_status"] == "STOP" and event["authorization"] == "NONE",
                 "event source status changed", key=key, action="verify_event")
        active = carry[(signal, security)]["active"] == "1"
        _require((event["rule"] == "ACTIVE") == active, "event activity differs", key=key, action="verify_event")
        row = _event_base(event)
        previous = [entry for entry in exits.values() if entry["security_id"] == security
                    and entry["signal"] <= signal and entry["execution"] < day]
        _require(len(previous) <= 1, "ambiguous initial exit", key=key, action="verify_event")
        if not previous:
            row.update(reason="ACTIVE_NO_PRIOR_EXIT" if active else "NO_PRIOR_EXIT", at_zero_bp="UNKNOWN",
                       at_first_not_proven="UNKNOWN")
            output.append(row)
            continue
        initial = previous[0]
        row.update(exit_signal=initial["signal"], exit_date=initial["execution"])
        timeline = sorted((item for (s, sec), item in carry.items()
                           if sec == security and initial["signal"] <= s <= signal), key=lambda x: x["signal"])
        breaks = [item["signal"] for item in timeline if item["signal"] > initial["signal"] and item["active"] == "1"]
        if breaks:
            row.update(active_break_signal=breaks[0], reason="NEW_ACTIVITY_BREAKS_CARRY", at_zero_bp="UNKNOWN",
                       at_first_not_proven="UNKNOWN")
            output.append(row)
            continue
        _require(not active, "active event cannot inherit zero", key=key, action="verify_event")
        attempts = []
        for item in before_event(timeline, day):
            att_key = (item["signal"], security)
            price_key = (item["signal"], item["first_close_date"], security)
            attempt_row = attempt(item, marks.get(att_key), closes.get(price_key))
            attempts.append(attempt_row)
            out = dict(_event_base(event), record_type="ATTEMPT", exit_signal=initial["signal"],
                       exit_date=initial["execution"], attempt_signal=attempt_row["signal"],
                       attempt_date=attempt_row["date"], mark_status=attempt_row["mark_status"],
                       price_status=attempt_row["price_status"], mark_usd=attempt_row["mark_usd"],
                       price_usd=attempt_row["price_usd"], limit_cents=attempt_row["limit_cents"],
                       last_full_bp=attempt_row["last_full_bp"], first_not_full_bp=attempt_row["first_not_full_bp"],
                       price_at_last_full=attempt_row["price_at_last_full"],
                       price_at_first_not_full=attempt_row["price_at_first_not_full"], reason=attempt_row["reason"])
            output.append(out)
        row.update(_all_bounds(attempts))
        row["reason"] = "REQUIRES_COMPLETE_EXIT_AND_NO_EXTERNAL_INFLOW"
        output.append(row)
    event_rows = [row for row in output if row["record_type"] == "EVENT"]
    _require(len(event_rows) == 14 and sum(row["reason"] in ("NEW_ACTIVITY_BREAKS_CARRY", "ACTIVE_NO_PRIOR_EXIT")
                                          for row in event_rows) == 3, "active-event coverage differs")
    # Эталонные числа штаба используются только после собственной сборки
    for key, reference in exits.items():
        source = carry[(key[0], key[2])]
        _require(source["active"] == "0" and source["possible_before"] == "1" and source["rule"] == "FULL_EXIT"
                 and source["first_close_date"] == key[1], "initial exit differs from carry", action="verify_reference")
        actual = attempt(source, marks[(key[0], key[2])], closes[(key[0], key[1], key[2])])
        _require(actual["status"] == "AVAILABLE" and _exact(reference["mark_usd"], positive=True) == _exact(actual["mark_usd"], positive=True)
                 and _exact(reference["close_usd"], positive=True) == _exact(actual["price_usd"], positive=True)
                 and int(reference["limit_cents"]) == actual["limit_cents"]
                 and _exact(reference["headroom_cents"]) == _exact(actual["price_usd"], positive=True) * 100 - actual["limit_cents"]
                 and int(reference["last_full_bp"]) == actual["last_full_bp"]
                 and int(reference["first_below_bp"]) == actual["first_not_full_bp"],
                 "initial exit reference differs", key=dict(zip(("signal", "execution", "security_id"), key)),
                 action="verify_reference")
    return [{field: row.get(field, "") for field in FIELDS} for row in output]


def build(read):
    """Проверить источники и вывести границы для каждого спорного события"""
    return _calculate(_read_sources(read))


def residual(initial, filled, arrival):
    """Остаток отдельного искусственного примера без подмены неизвестного нулем"""
    if any(value is None for value in (initial, filled, arrival)):
        return None
    if any(type(value) is not int or value < 0 for value in (initial, filled, arrival)) or filled > initial:
        raise Stop("invalid synthetic quantities", action="verify_example")
    return initial - filled + arrival


def examples():
    """Изолированные случаи границ применимости без заявки или допуска"""
    cases = (
        ("complete_exit", 10, 10, 0, "CONDITIONAL_ONLY", "NO_EXTERNAL_INFLOW_AND_FULL_EXIT"),
        ("partial_exit", 10, 9, 0, "ZERO_NOT_PROVEN", "PARTIAL_EXIT_LEAVES_POSITION"),
        ("external_arrival", 10, 10, 1, "ZERO_NOT_PROVEN", "EXTERNAL_ARRIVAL_AFTER_EXIT"),
        ("unknown_position", None, None, 0, "UNKNOWN", "UNKNOWN_IS_NOT_ZERO"),
    )
    result = []
    for name, initial, filled, arrival, conclusion, reason in cases:
        value = residual(initial, filled, arrival)
        result.append({"case": name, "scope": "TEST_ONLY", "authorization": "NOT_GRANTED",
                       "initial_quantity": "UNKNOWN" if initial is None else initial,
                       "filled_quantity": "UNKNOWN" if filled is None else filled, "external_arrival": arrival,
                       "modeled_residual": "UNKNOWN" if value is None else value,
                       "conclusion": conclusion, "reason": reason})
    return result
