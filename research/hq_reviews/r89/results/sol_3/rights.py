"""Точные исходы и парные потери по четырем способам учета прав R89."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


KEY = ("year", "signal", "i", "j", "security_i", "security_j")
MODES = ("accrued", "paid", "available", "price_only")
AMOUNTS = ("accrued_usd", "paid_by_exit_usd", "available_at_exit_open_usd")
STATUS_FIELDS = ("accrual_status", "payment_status", "availability_status")
KNOWN = "CONDITIONAL"
UNKNOWN = "UNKNOWN"
NO_HORIZON = "NO_HORIZON"
OUTSIDE = "OUTSIDE"


class InvalidInput(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def key_text(key):
    return "/".join(map(str, key))


def require(condition, key, reason):
    if not condition:
        raise InvalidInput(key_text(key) if isinstance(key, tuple) else key, reason)


def integer(text, key):
    require(isinstance(text, str) and text.isascii() and text.isdecimal(),
            key, "INVALID_NONNEGATIVE_INTEGER")
    return int(text)


def number(text, key):
    if text == "":
        return None
    require(isinstance(text, str), key, "INVALID_FRACTION")
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise InvalidInput(key_text(key) if isinstance(key, tuple) else key, "INVALID_FRACTION") from None


def iso(text, key):
    try:
        parsed = date.fromisoformat(text)
    except (ValueError, TypeError):
        raise InvalidInput(key_text(key) if isinstance(key, tuple) else key, "INVALID_ISO_DATE") from None
    require(parsed.isoformat() == text, key, "INVALID_ISO_DATE")
    return parsed


def leg_key(row):
    return row["year"], row["signal"], integer(row["ordinal"], "ordinal"), row["security_id"]


def pair_key(row):
    return (row["year"], row["signal"], integer(row["i"], "i"), integer(row["j"], "j"),
            row["security_i"], row["security_j"])


def order(gap):
    if gap is None:
        return UNKNOWN
    if gap == 0:
        return "TIE"
    return "I" if gap > 0 else "J"


def brier(probability, winner):
    if winner == "I":
        return (1 - probability) ** 2
    if winner == "J":
        return probability ** 2
    if winner == "TIE":
        return Fraction(1, 2) * ((1 - probability) ** 2 + probability ** 2)
    return None


def correct(probability, winner):
    if winner in (UNKNOWN, NO_HORIZON):
        return None
    predicted = order(probability - Fraction(1, 2))
    if "TIE" in (winner, predicted):
        return Fraction(1, 2)
    return Fraction(int(winner == predicted))


def transition(before, after):
    if before == NO_HORIZON or after == NO_HORIZON:
        return NO_HORIZON
    if before == UNKNOWN or after == UNKNOWN:
        return UNKNOWN
    if before == after:
        return "UNCHANGED"
    if before == "TIE":
        return "TIE_TO_" + after
    return before + "_TO_" + after


def realized_return(entry_cents, exit_cents, right_usd):
    if entry_cents is None or exit_cents is None or right_usd is None:
        return None
    return Fraction(exit_cents - entry_cents + 100 * right_usd, entry_cents)


def one_leg_tie(gap, entry_cents, side):
    """Добавка USD на одну выбранную акцию до равенства, с ее знаком."""
    return Fraction((-gap if side == "I" else gap) * entry_cents, 100)


def _credit_flag(event, flag, clock, exit, key):
    observed = event[flag]
    require(observed in ("", "True", "False"), key, "INVALID_PAYMENT_FLAG")
    if clock == OUTSIDE:
        expect = "False"
    elif clock:
        iso(clock, key)
        expect = str(clock <= exit)
    else:
        expect = ""
    if event["eligibility"] == "EXCLUDED_ENTRY":
        expect = ""
    require(observed == expect, key, "EVENT_FLAG_DATE_MISMATCH")


def event_credit(event, mode):
    if event["eligibility"] == "EXCLUDED_ENTRY" or mode == "price_only":
        return Fraction(0)
    amount = number(event["cash_usd"], leg_key(event))
    if mode == "accrued":
        return amount
    field = "paid_by_exit" if mode == "paid" else "available_by_exit_open"
    flag = event[field]
    return amount if flag == "True" else (Fraction(0) if flag == "False" else None)


def _events(row, events, key):
    seen = set()
    for event in events:
        event_day = event["event_date"]
        event_key = (*key, event_day, event["kind"])
        require(leg_key(event) == key and (event["entry"], event["exit"]) == (row["entry"], row["exit"]),
                event_key, "EVENT_INTERVAL_KEY_MISMATCH")
        iso(event_day, event_key)
        require(row["entry"] <= event_day <= row["exit"], event_key, "EVENT_OUTSIDE_INTERVAL")
        require(event_key not in seen, event_key, "DUPLICATE_INTERVAL_EVENT")
        seen.add(event_key)
        expected = "EXCLUDED_ENTRY" if event_day == row["entry"] else "INCLUDED"
        require(event["eligibility"] == expected, event_key, "WRONG_ENTITLEMENT_BOUNDARY")
        value = number(event["cash_usd"], event_key)
        require(value is None or value >= 0, event_key, "NEGATIVE_EVENT_AMOUNT")
        if event["source_status"] != KNOWN:
            require(value is None, event_key, "UNSUPPORTED_EVENT_WITH_AMOUNT")
        close = event["plan_close"] or (OUTSIDE if event["plan_close_status"] == OUTSIDE else "")
        opening = event["available_open"] or (OUTSIDE if event["available_status"] == OUTSIDE else "")
        if close and close != OUTSIDE and opening and opening != OUTSIDE:
            require(event_day <= close < opening, event_key, "INVALID_PAYMENT_SEQUENCE")
        _credit_flag(event, "paid_by_exit", close, row["exit"], event_key)
        _credit_flag(event, "available_by_exit_open", opening, row["exit"], event_key)
        require(event["available_by_exit_open"] != "True" or event["paid_by_exit"] == "True",
                event_key, "AVAILABLE_BEFORE_PAYMENT")
    observed = (
        sum(e["event_date"] == row["entry"] for e in events),
        sum(e["event_date"] == row["exit"] for e in events),
        sum(e["eligibility"] == "INCLUDED" for e in events),
    )
    reported = tuple(integer(row[name], key) for name in ("entry_event_rows", "exit_event_rows", "entitled_event_rows"))
    require(observed == reported, key, "INTERVAL_EVENT_COVERAGE_MISMATCH")


@dataclass(frozen=True, slots=True)
class Leg:
    key: tuple
    entry: str
    exit: str
    sessions: str
    status: str
    entry_cents: Fraction | None
    exit_cents: Fraction | None
    returns: dict
    events: tuple
    reason: str


def parse_leg(row, events):
    key = leg_key(row)
    year, signal, ordinal, _ = key
    status = row["status"]
    entry, exit = row["entry"], row["exit"]
    iso(signal, key)
    iso(entry, key)
    require(1 <= ordinal <= 16 and signal < entry and entry[:4] == year, key, "INVALID_INTERVAL_KEY")
    require(status in (KNOWN, UNKNOWN, NO_HORIZON), key, "INVALID_INTERVAL_STATUS")
    empty = dict.fromkeys(MODES)
    en, ex = (number(row[field], key) for field in ("entry_cents", "exit_cents"))
    amounts = {mode: number(row[field], key) for mode, field in zip(MODES[:3], AMOUNTS, strict=True)}
    if status == NO_HORIZON:
        require(not exit and not events and ex is None and all(x is None for x in amounts.values()),
                key, "NO_HORIZON_WITH_REALIZATION")
        return Leg(key, entry, "", row["sessions_inclusive"], status, en, None, empty, (), NO_HORIZON)
    iso(exit, key)
    require(entry < exit and exit[:4] == year and integer(row["sessions_inclusive"], key) >= 2,
            key, "INVALID_FULL_INTERVAL")
    _events(row, events, key)
    if status == UNKNOWN:
        reason = "|".join(filter(None, (row["price_gaps"], row["event_blockers"]))) or UNKNOWN
        return Leg(key, entry, exit, row["sessions_inclusive"], status, en, ex, empty, tuple(events), reason)

    require(en is not None and ex is not None and en > 0 and ex > 0
            and en.denominator == ex.denominator == 1 and row["price_status"] == KNOWN,
            key, "CONDITIONAL_PRICES_MISSING")
    for mode, field in zip(MODES[:3], STATUS_FIELDS, strict=True):
        amount = amounts[mode]
        status_of_amount = row[field]
        if status_of_amount == KNOWN:
            included = [event_credit(event, mode) for event in events]
            require(amount is not None and amount >= 0 and None not in included
                    and sum(included, Fraction(0)) == amount, key, "EVENT_AMOUNT_MISMATCH_" + mode)
        else:
            require(status_of_amount == UNKNOWN and amount is None, key, "UNRECOGNIZED_RIGHT_STATUS")
    require(amounts["accrued"] is not None, key, "CONDITIONAL_ACCRUAL_MISSING")
    amounts["price_only"] = Fraction(0)
    values = {mode: realized_return(en, ex, amount) for mode, amount in amounts.items()}
    for mode, field in zip(MODES[:3], ("return_accrued_bp", "return_paid_bp", "return_available_bp"), strict=True):
        observed = number(row[field], key)
        require(observed == (values[mode] * 10000 if values[mode] is not None else None),
                key, "R80_RETURN_MISMATCH_" + mode)
    return Leg(key, entry, exit, row["sessions_inclusive"], status, en, ex, values, tuple(events), "")


@dataclass(frozen=True, slots=True)
class Pair:
    key: tuple
    left: Leg
    right: Leg
    status: str
    p_h: Fraction
    p_b: Fraction
    margins: dict
    winners: dict

    def scoring(self, mode):
        w = self.winners[mode]
        return brier(self.p_h, w), brier(self.p_b, w), correct(self.p_h, w), correct(self.p_b, w)


def forecast_probability(row, prefix):
    key = pair_key(row)
    wins = integer(row[prefix + "_wins"], key)
    ties = integer(row[prefix + "_ties"], key)
    n = integer(row[prefix + "_numerator"], key)
    require(wins + ties <= 60 and n == 2 * wins + ties, key, "INVALID_FORECAST_COUNTS")
    return Fraction(n, 120)


def compare_pair(forecast, outcome, left, right):
    key = pair_key(outcome)
    year, signal, i, j, security_i, security_j = key
    require(key == pair_key(forecast) and 1 <= i < j <= 16 and security_i != security_j,
            key, "PAIR_KEY_OR_ORDER")
    require((left.key, right.key) == ((year, signal, i, security_i), (year, signal, j, security_j)),
            key, "LEGS_OUTSIDE_PAIR")
    dates = (left.entry, left.exit, left.sessions)
    require(dates == (right.entry, right.exit, right.sessions), key, "PAIR_INTERVAL_MISMATCH")
    actual_status = outcome["status"]
    if NO_HORIZON in (left.status, right.status):
        require(left.status == right.status == NO_HORIZON, key, "MIXED_HORIZON")
        expected = NO_HORIZON
    else:
        expected = UNKNOWN if UNKNOWN in (left.status, right.status) else KNOWN
    require(actual_status == expected, key, "R89_STATUS_MISMATCH")
    if expected == NO_HORIZON:
        require(not outcome["exit"] and not outcome["sessions"] and outcome["entry"] in ("", left.entry),
                key, "NO_HORIZON_WITH_REALIZATION")
    else:
        require(dates == (outcome["entry"], outcome["exit"], outcome["sessions"]),
                key, "R89_PAIR_INTERVAL_MISMATCH")
    require(number(outcome["y_i"], key) == left.returns["accrued"]
            and number(outcome["y_j"], key) == right.returns["accrued"], key, "R89_ACCRUAL_INPUT_MISMATCH")

    gaps = {}
    labels = {}
    for mode in MODES:
        y_i, y_j = left.returns[mode], right.returns[mode]
        both = expected == KNOWN and y_i is not None and y_j is not None
        gaps[mode] = y_i - y_j if both else None
        labels[mode] = order(gaps[mode]) if expected == KNOWN else expected
    expected_winner = labels["accrued"] if expected == KNOWN else ""
    require(outcome["winner"] == expected_winner, key, "R89_WINNER_MISMATCH")
    return Pair(key, left, right, actual_status, forecast_probability(forecast, "h"),
                forecast_probability(forecast, "b"), gaps, labels)


def removed_events(pair, before, after):
    """События с изменившейся суммой и их вклад в разность i минус j."""
    for side, leg, sign in (("I", pair.left, 1), ("J", pair.right, -1)):
        for event in leg.events:
            old, new = event_credit(event, before), event_credit(event, after)
            if old is not None and new is not None and old != new:
                yield side, leg, event, new - old, sign * (new - old) * 100 / leg.entry_cents
