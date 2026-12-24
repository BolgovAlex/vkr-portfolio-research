"""Изолированное исследование условных остатков без заявок и допуска"""

import csv
import hashlib
import io
import re
from collections import Counter
from datetime import date
from fractions import Fraction


EVENTS = "research/hq_reviews/r32/inputs/events.csv"
BUDGETS = "research/hq_reviews/r32/inputs/budgets.csv"
BOUNDS = "research/hq_reviews/r31/results/terra_a/output/bounds.csv"
PRICES = "research/hq_reviews/r30/results/terra_a/output/prices.csv"
PINS = {
    EVENTS: "5ba23a59241d0d0aaf8d12b9343a996cd49086a2898cbe99c627927172b7aab3",
    BUDGETS: "b9271c76d42b1e960fff06b4f3a91671072d94c60deb12b86e06298e7b26d17d",
    BOUNDS: "72d78f3b955a5e990272c81ccac6d66029f3a26ceaca8fb93fd0d06e13f11a86",
    PRICES: "8667fc47826138850c0294e6e09560de51d2fe9bc2bc04037a049d2061f95454",
}
FIELDS = (
    "event_signal", "event_date", "security_id", "symbol", "common_drop_bp", "initial_shares", "fill_fraction",
    "opportunities", "eligible_opportunities", "unknown_opportunities", "integer_attempts", "integer_nonzero_fills",
    "integer_lot_stalls", "integer_residual", "integer_first_zero", "integer_no_zero_reason", "continuous_residual",
    "continuous_first_zero", "continuous_no_zero_reason", "continuous_all_prices_pass", "price_effect_continuous",
    "lot_effect", "cap_min_integer", "cap_max_integer", "cap_min_continuous", "cap_max_continuous",
    "cap_zero_possible", "cap_first_possible_zero", "cap_guaranteed_zero", "cap_first_guaranteed_zero", "status",
    "source_price_status", "source_event_status", "scope", "authorization", "last_accepted_date",
)
EXCLUDED_FIELDS = ("event_signal", "event_date", "security_id", "symbol", "group", "excluded_opportunities", "source_price_status",
                   "source_event_status", "reason", "scope", "authorization", "last_accepted_date")
EVENT_KEY = ("signal", "date", "security_id")
BOUND_EVENT_KEY = ("event_signal", "event_date", "security_id")
NATURAL = re.compile(r"(?:0|[1-9][0-9]*)\Z")
FIRST = date(2019, 12, 31)
LAST = date(2020, 12, 30)


class Stop(ValueError):
    """Остановка с ключом, причиной и действием"""

    def __init__(self, reason, *, key=None, action="residual"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _require(condition, reason, *, key=None, action="residual"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or not FIRST <= parsed <= LAST:
            raise ValueError("noncanonical or outside development")
        return parsed
    except (ValueError, TypeError) as error:
        raise Stop("invalid or out-of-period date", action="verify_date") from error


def _fraction(value, label, *, positive=False):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise Stop(label + ": missing or inexact number", action="verify_number")
    try:
        result = Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop(label + ": invalid exact number", action="verify_number") from error
    if positive and result <= 0:
        raise Stop(label + ": nonpositive number", action="verify_number")
    return result


def _natural(value, label):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and NATURAL.fullmatch(value):
        return int(value)
    raise Stop(label + ": invalid natural number", action="verify_number")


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


def _read_sources(read):
    result = {}
    for path, digest in PINS.items():
        raw = read(path)
        _require(isinstance(raw, bytes) and hashlib.sha256(raw).hexdigest() == digest,
                 "input SHA mismatch", key={"path": path}, action="verify_source")
        result[path] = _csv(raw, path)
    return result


def _opportunities(opportunities, bp, event_date=None):
    if type(bp) is not int or not 0 <= bp <= 10000:
        raise Stop("basis points outside integer grid", action="verify_stress")
    if not isinstance(opportunities, (list, tuple)):
        raise Stop("opportunities must be a sequence", action="verify_opportunity")
    event = _day(event_date) if event_date is not None else None
    previous = None
    result = []
    for item in opportunities:
        _require(isinstance(item, dict), "opportunity must be a dictionary", action="verify_opportunity")
        day = _day(item.get("date"))
        key = {"date": item["date"]}
        _require(previous is None or previous < day, "opportunities duplicated or unordered", key=key, action="verify_opportunity")
        _require(event is None or day < event, "opportunity is not before event", key=key, action="verify_opportunity")
        previous = day
        status = item.get("price_status")
        _require(status in ("CONDITIONAL", "UNKNOWN"), "invalid opportunity status", key=key, action="verify_opportunity")
        limit = item.get("limit_cents")
        if limit is None or limit == "":
            limit = None
        else:
            try:
                limit = _natural(limit, "limit")
            except Stop as error:
                raise Stop(error.reason, key=key, action="verify_opportunity") from error
        price = item.get("price_usd")
        if status == "UNKNOWN":
            _require(price in (None, ""), "unknown price cannot be admitted", key=key, action="verify_opportunity")
            result.append((item["date"], None))
            continue
        _require(limit is not None, "conditional price lacks limit", key=key, action="verify_opportunity")
        try:
            price = _fraction(price, "price", positive=True) * Fraction(10000 - bp, 10000)
        except Stop as error:
            raise Stop(error.reason, key=key, action="verify_opportunity") from error
        result.append((item["date"], price > 0 and price >= Fraction(limit, 100)))
    return result


def simulate(initial, fraction, opportunities, bp, *, event_date=None):
    """Вернуть точные остатки при фиксированной доле и границы при доле как потолке"""
    _require(type(initial) is int and initial > 0, "initial shares must be a positive integer", action="verify_quantity")
    fraction = _fraction(fraction, "fraction", positive=True)
    _require(fraction <= 1, "fraction exceeds one", action="verify_quantity")
    flags = _opportunities(opportunities, bp, event_date)
    unknown = sum(value is None for _, value in flags)
    eligible = sum(value is True for _, value in flags)
    if unknown:
        return {"status": "UNKNOWN", "opportunities": len(flags), "eligible_opportunities": eligible,
                "unknown_opportunities": unknown, "integer_residual": None, "continuous_residual": None,
                "integer_first_zero": "", "continuous_first_zero": "", "reason": "UNKNOWN_OPPORTUNITY"}
    integer = initial
    continuous = Fraction(initial)
    attempts = fills = stalls = 0
    zero_integer = zero_continuous = ""
    for day, allowed in flags:
        if integer > 0:
            attempts += 1
            if allowed:
                quantity = integer * fraction
                executed = quantity.numerator // quantity.denominator
                if executed:
                    fills += 1
                else:
                    stalls += 1
                integer -= executed
                if integer == 0 and not zero_integer:
                    zero_integer = day
        if continuous > 0 and allowed:
            continuous -= fraction * continuous
            if continuous == 0 and not zero_continuous:
                zero_continuous = day
    all_prices_pass = Fraction(initial) * (1 - fraction) ** len(flags)
    price_effect = continuous - all_prices_pass
    lot_effect = Fraction(integer) - continuous
    _require(price_effect >= 0 and lot_effect >= 0 and
             Fraction(integer) == all_prices_pass + price_effect + lot_effect,
             "residual decomposition differs", action="verify_residual")
    if integer == 0:
        int_reason = ""
    elif eligible == 0:
        int_reason = "NO_ELIGIBLE_PRICE"
    elif stalls:
        int_reason = "PARTIAL_FRACTION_AND_LOT_STALL"
    else:
        int_reason = "PARTIAL_FRACTION_REMAINDER"
    cont_reason = "" if continuous == 0 else ("NO_ELIGIBLE_PRICE" if eligible == 0 else "PARTIAL_FRACTION_REMAINDER")
    return {"status": "CONDITIONAL", "opportunities": len(flags), "eligible_opportunities": eligible,
            "unknown_opportunities": 0, "integer_attempts": attempts, "integer_nonzero_fills": fills,
            "integer_lot_stalls": stalls, "integer_residual": integer, "integer_first_zero": zero_integer,
            "integer_no_zero_reason": int_reason, "continuous_residual": continuous,
            "continuous_first_zero": zero_continuous, "continuous_no_zero_reason": cont_reason,
            "continuous_all_prices_pass": all_prices_pass, "price_effect_continuous": price_effect,
            "lot_effect": lot_effect, "cap_min_integer": integer, "cap_max_integer": initial,
            "cap_min_continuous": continuous, "cap_max_continuous": Fraction(initial),
            "cap_zero_possible": "YES" if integer == 0 else "NO", "cap_first_possible_zero": zero_integer,
            "cap_guaranteed_zero": "NO", "cap_first_guaranteed_zero": ""}


def _event_key(row, *, source=False):
    fields = EVENT_KEY if source else BOUND_EVENT_KEY
    return tuple(row[name] for name in fields)


def _validate_sources(data):
    events = _index(data[EVENTS], EVENT_KEY, "events")
    prices = _index(data[PRICES], EVENT_KEY, "prices")
    budgets = _index(data[BUDGETS], ("common_drop_bp",), "budgets")
    bound_rows = data[BOUNDS]
    event_rows = _index([row for row in bound_rows if row["record_type"] == "EVENT"], BOUND_EVENT_KEY, "bound events")
    attempt_rows = [row for row in bound_rows if row["record_type"] == "ATTEMPT"]
    _require(len(bound_rows) == 61 and len(event_rows) == 14 and len(attempt_rows) == 47 and
             len(events) == 14 and set(event_rows) == set(events), "event or attempt coverage differs", action="verify_source")
    _require(len(prices) == 43 and all(row["price_status"] == "UNKNOWN" and row["authorization"] == "NONE" for row in prices.values())
             and Counter(row["event_status"] for row in prices.values()) == {"STOP": 14, "NO_SOURCE_ROW": 29},
             "source unknown or event status differs", action="verify_source")
    _require(len(budgets) == 9, "budget coverage differs", action="verify_source")
    drops = sorted(_natural(key[0], "budget") for key in budgets)
    _require(all(0 <= value <= 10000 for value in drops) and len(set(drops)) == 9, "budget values invalid", action="verify_source")
    attempts = {}
    seen = set()
    for row in attempt_rows:
        key = _event_key(row)
        full_key = (*key, row["attempt_signal"], row["attempt_date"])
        _require(key in events and full_key not in seen, "attempt key duplicated or orphaned", key=dict(zip(BOUND_EVENT_KEY, key)), action="verify_source")
        seen.add(full_key)
        attempts.setdefault(key, []).append(row)
    _require(sum(len(value) for key, value in attempts.items() if events[key]["group"] == "BASIS") == 5,
             "PFE attempt coverage differs", action="verify_source")
    _require(sum(len(value) for key, value in attempts.items() if events[key]["group"] == "EXIT_CASH") == 42,
             "cash attempt coverage differs", action="verify_source")
    _require(Counter(row["group"] for row in events.values()) == {"EXIT_CASH": 10, "ACTIVE": 3, "BASIS": 1},
             "event groups differ", action="verify_source")
    for key, event in events.items():
        context = dict(zip(EVENT_KEY, key))
        signal, day = _day(key[0]), _day(key[1])
        _require(signal < day and key in prices, "event calendar or source key differs", key=context, action="verify_source")
        base = event_rows[key]
        source = prices[key]
        _require(event["source"] == base["source_event_status"] == source["event_status"] == "STOP"
                 and event["available"] == base["source_price_status"] == source["price_status"] == "UNKNOWN"
                 and event["scope"] == base["scope"] == "TEST_ONLY"
                 and event["authorization"] == base["authorization"] == "NOT_GRANTED"
                 and event["symbol"] == base["symbol"] == source["symbol"], "event status or identity differs", key=context, action="verify_source")
        if event["group"] == "ACTIVE":
            _require(not attempts.get(key) and base["reason"] in ("ACTIVE_NO_PRIOR_EXIT", "NEW_ACTIVITY_BREAKS_CARRY"),
                     "active event cannot carry an exit", key=context, action="verify_source")
        if event["group"] == "BASIS":
            _require(event["symbol"] == "PFE" and key[1] == "2020-11-17", "basis exclusion differs", key=context, action="verify_source")
        if event["group"] == "EXIT_CASH":
            _require(base["reason"] == "REQUIRES_COMPLETE_EXIT_AND_NO_EXTERNAL_INFLOW" and not base["active_break_signal"],
                     "cash event cannot inherit the selected exit", key=context, action="verify_source")
    return events, event_rows, attempts, prices, budgets, drops


def _cash_opportunities(key, event, base, rows):
    context = dict(zip(EVENT_KEY, key))
    result = []
    previous = None
    for row in rows:
        signal, day = _day(row["attempt_signal"]), _day(row["attempt_date"])
        _require(_day(base["exit_signal"]) <= signal < day < _day(key[1]) and signal <= _day(key[0]) and
                 (previous is None or previous < day), "attempt time or order invalid", key=context, action="verify_opportunity")
        previous = day
        _require(row["source_price_status"] == "UNKNOWN" and row["source_event_status"] == "STOP" and
                 row["scope"] == "TEST_ONLY" and row["authorization"] == "NOT_GRANTED" and
                 row["symbol"] == event["symbol"] and row["event_rule"] == base["event_rule"] and
                 row["exit_signal"] == base["exit_signal"] and row["exit_date"] == base["exit_date"] and
                 not row["active_break_signal"] and row["mark_status"] == "CONDITIONAL" and row["price_status"] == "CONDITIONAL",
                 "attempt source or admission status differs", key=context, action="verify_opportunity")
        mark = _fraction(row["mark_usd"], "mark", positive=True)
        cents = _natural(row["limit_cents"], "limit")
        numerator = mark * 95
        _require(cents == -(-numerator.numerator // numerator.denominator), "attempt limit differs from mark", key=context, action="verify_opportunity")
        price = _fraction(row["price_usd"], "price", positive=True)
        limit = Fraction(cents, 100)
        last = -1 if price < limit else min(9999, int(10000 * (price - limit) // price))
        first = last + 1
        _require(row["last_full_bp"] == str(last) and row["first_not_full_bp"] == str(first) and
                 (row["price_at_last_full"] == "" if last < 0 else
                  _fraction(row["price_at_last_full"], "boundary") == price * Fraction(10000 - last, 10000)) and
                 _fraction(row["price_at_first_not_full"], "boundary") == price * Fraction(10000 - first, 10000),
                 "attempt boundary differs from exact source", key=context, action="verify_opportunity")
        result.append({"date": row["attempt_date"], "price_usd": row["price_usd"],
                       "limit_cents": cents, "price_status": "CONDITIONAL"})
    _require(result and len(result) == _natural(base["known_attempts"], "known attempts") and base["unknown_attempts"] == "0",
             "known attempt coverage differs", key=context, action="verify_opportunity")
    return result


def _check_controls(results, events, event_rows, budgets, drops, opportunities):
    """Сопоставить закрепленные контрольные числа после вычисления"""
    for key, event in events.items():
        if event["group"] != "EXIT_CASH":
            continue
        context = dict(zip(EVENT_KEY, key))
        group = opportunities[key]
        _require(len(group) == _natural(event["opportunities"], "opportunities"), "HQ opportunity count differs", key=context, action="verify_control")
        first_loss = next((bp for bp in range(10001) if not _opportunities(group[:1], bp, key[1])[0][1]), None)
        all_loss = next((bp for bp in range(10001) if not any(flag for _, flag in _opportunities(group, bp, key[1]))), None)
        _require(first_loss is not None and all_loss is not None and first_loss == _natural(event["first_loss_bp"], "first loss") and
                 all_loss == _natural(event["all_loss_bp"], "all loss") and
                 all_loss == _natural(event_rows[key]["all_first_not_proven_bp"], "R31 boundary"),
                 "HQ or R31 exit boundary differs", key=context, action="verify_control")
    for bp in drops:
        selected = [row for row in results if row["common_drop_bp"] == bp and row["initial_shares"] == 1 and row["fill_fraction"] == "1"]
        _require(len(selected) == 10, "full exit controls incomplete", action="verify_control")
        zero = sum(row["integer_residual"] == 0 for row in selected)
        control = budgets[(str(bp),)]
        _require(zero == _natural(control["conditional_zero"], "zero control") and
                 10 - zero == _natural(control["exit_no_proof"], "no-proof control") and
                 control["source_stops"] == "14" and control["scope"] == "TEST_ONLY" and
                 control["authorization"] == "NOT_GRANTED", "HQ budget control differs", key={"common_drop_bp": str(bp)}, action="verify_control")


def build(read):
    """Рассчитать 810 условных сценариев и четыре отдельные границы вывода"""
    data = _read_sources(read)
    events, event_rows, attempts, _, budgets, drops = _validate_sources(data)
    opportunities = {}
    excluded = []
    for key, event in sorted(events.items()):
        base = event_rows[key]
        if event["group"] == "EXIT_CASH":
            opportunities[key] = _cash_opportunities(key, event, base, attempts.get(key, []))
        else:
            excluded.append({"event_signal": key[0], "event_date": key[1], "security_id": key[2], "symbol": event["symbol"],
                             "group": event["group"], "excluded_opportunities": len(attempts.get(key, [])),
                             "source_price_status": "UNKNOWN", "source_event_status": "STOP",
                             "reason": "ACTIVE_POSITION_NOT_ESTABLISHED" if event["group"] == "ACTIVE" else "PFE_BASIS_AND_OLD_RIGHTS_STOP",
                             "scope": "TEST_ONLY", "authorization": "NOT_GRANTED", "last_accepted_date": "UNKNOWN"})
    results = []
    for key, group in opportunities.items():
        event = events[key]
        for bp in drops:
            for initial in (1, 10, 100):
                for fraction in (Fraction(1), Fraction(9, 10), Fraction(1, 2)):
                    outcome = simulate(initial, fraction, group, bp, event_date=key[1])
                    _require(outcome["status"] == "CONDITIONAL", "source opportunity unknown", key=dict(zip(EVENT_KEY, key)), action="verify_opportunity")
                    results.append(dict(event_signal=key[0], event_date=key[1], security_id=key[2], symbol=event["symbol"],
                                        common_drop_bp=bp, initial_shares=initial, fill_fraction=str(fraction),
                                        source_price_status="UNKNOWN", source_event_status="STOP", scope="TEST_ONLY",
                                        authorization="NOT_GRANTED", last_accepted_date="UNKNOWN", **outcome))
    _require(len(results) == 810 and len(excluded) == 4, "scenario coverage differs", action="verify_coverage")
    _check_controls(results, events, event_rows, budgets, drops, opportunities)
    return {"residuals": [{field: row.get(field, "") for field in FIELDS} for row in results],
            "excluded": [{field: row.get(field, "") for field in EXCLUDED_FIELDS} for row in excluded]}
