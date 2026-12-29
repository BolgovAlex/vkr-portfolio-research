"""Точное разложение исполнений двух отдельных учебных книг"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

CENT = 10_000
BASIS = 10_000
FEE_BP = 3
CODES = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))
MODELS = ("H", "B", "M")
YEARS = ("2019", "2021")
PARTS: tuple[str, ...] = ("common", "same_side_quantity", "opposite_side", "different_security")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def stop(condition, key, reason):
    if not condition:
        raise Issue("STOP", key, reason)


def field(record, name, key):
    stop(isinstance(record, dict), key, "EXPECTED_OBJECT")
    if name not in record or record[name] is None or record[name] == "UNKNOWN":
        raise Issue("UNKNOWN", f"{key}/{name}", "REQUIRED_FIELD_MISSING")
    return record[name]


def integer(row, name, key, lower=None):
    value = field(row, name, key)
    stop(type(value) is int and (lower is None or value >= lower), f"{key}/{name}", "INVALID_INTEGER")
    return value


def iso_day(value, key):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise Issue("STOP", key, "EXPECTED_ISO_DATE")


@dataclass(frozen=True)
class Money:
    gross_micro: int = 0
    fees_micro: int = 0
    quote_move_micro: int = 0
    signal_nominal_micro: int = 0

    def __add__(self, other):
        return Money(self.gross_micro + other.gross_micro, self.fees_micro + other.fees_micro,
                     self.quote_move_micro + other.quote_move_micro,
                     self.signal_nominal_micro + other.signal_nominal_micro)

    def fields(self, prefix):
        return {prefix + name: amount for name, amount in vars(self).items()}

    @property
    def move_bp(self):
        return Fraction(self.quote_move_micro * BASIS, self.signal_nominal_micro) if self.signal_nominal_micro else None


@dataclass(frozen=True)
class Fill:
    signal: str
    date: str
    security: str
    side: str
    action: int
    filled: int
    mark: int
    close: int
    required_exit: bool

    @property
    def direction(self):
        return 1 if self.side == "buy" else -1

    def money(self, quantity):
        return Money(quantity * self.close * CENT, quantity * self.close * FEE_BP,
                     self.direction * quantity * (self.close - self.mark) * CENT, quantity * self.mark * CENT)

    @classmethod
    def from_row(cls, row, year, model, key):
        stop((field(row, "year", key), field(row, "model", key)) == (year, model), key, "WRONG_BOOK")
        signal = iso_day(field(row, "signal", key), f"{key}/signal")
        day = iso_day(field(row, "date", key), f"{key}/date")
        stop(signal < day and day[:4] == year, key, "ORDER_OUTSIDE_START")
        metric_status = row.get("signal_metrics_status", "OK")
        if metric_status in {"STOP", "UNKNOWN"}:
            raise Issue(metric_status, f"{key}/signal_metrics_status", "SIGNAL_METRICS_UNCONFIRMED")
        security, side = field(row, "security_id", key), field(row, "side", key)
        stop(isinstance(security, str) and security in CODES and side in ("buy", "sell"), key, "INVALID_CODE_OR_SIDE")
        action, done = (integer(row, name, key) for name in ("order_change", "filled"))
        mark, close, limit = (integer(row, name, key, 1) for name in ("signal_mark_cents", "close_cents", "limit_cents"))
        d = 1 if side == "buy" else -1
        stop(action * d > 0, key, "ORDER_SIDE_CONFLICT")
        required = field(row, "required_exit", key)
        stop(type(required) is bool and (not required or action < 0), key, "INVALID_REQUIRED_EXIT")
        expected_fill = action if d * (limit - close) >= 0 else 0
        stop(done == expected_fill, key, "FILL_CONTRADICTS_LIMIT")
        stop(field(row, "status", key) == ("FILLED" if done else "LIMIT_REJECT"), key, "FILL_STATUS_CONFLICT")
        fill = cls(signal, day, security, side, action, done, mark, close, required)
        actual, ordered = fill.money(abs(done)), fill.money(abs(action))
        for name, amount in (
            ("gross_micro", actual.gross_micro), ("fee_micro", actual.fees_micro),
            ("signal_nominal_micro", ordered.signal_nominal_micro),
            ("quote_move_micro_at_order_size", ordered.quote_move_micro),
        ):
            stop(integer(row, name, key) == amount, f"{key}/{name}", "MONEY_CONFLICT")
        return fill


def _index(rows, year, model, dates):
    result = {}
    seen = set()
    for pos, row in enumerate(rows):
        key = f"{model}/orders/{pos}"
        fill = Fill.from_row(row, year, model, key)
        name = fill.date, fill.security
        stop(fill.date in dates, key, "EXECUTION_OUTSIDE_COMMON_BOUNDARY")
        stop(name not in seen, key, "DUPLICATE_DATE_SECURITY")
        seen.add(name)
        result[(*name, fill.side)] = fill
    return result


def _format_money(left, right):
    bp_left, bp_right = left.move_bp, right.move_bp
    bp_diff = bp_left - bp_right if bp_left is not None and bp_right is not None else None
    return {
        **left.fields("left_"), **right.fields("right_"),
        "gross_diff_micro": left.gross_micro - right.gross_micro,
        "fees_diff_micro": left.fees_micro - right.fees_micro,
        "quote_move_diff_micro": left.quote_move_micro - right.quote_move_micro,
        "signal_nominal_diff_micro": left.signal_nominal_micro - right.signal_nominal_micro,
        "net_quote_and_fee_diff_micro": left.quote_move_micro + left.fees_micro - right.quote_move_micro - right.fees_micro,
        "left_quote_move_bp": str(bp_left) if bp_left is not None else None,
        "right_quote_move_bp": str(bp_right) if bp_right is not None else None,
        "quote_move_diff_bp": str(bp_diff) if bp_diff is not None else None,
        "left_bp_status": "OK" if bp_left is not None else "UNKNOWN",
        "right_bp_status": "OK" if bp_right is not None else "UNKNOWN",
        "diff_bp_status": "OK" if bp_diff is not None else "UNKNOWN",
        "bp_reason": "" if bp_diff is not None else "ZERO_EXECUTED_SIGNAL_NOMINAL",
    }


def _part_fields(amounts, totals):
    lpart, rpart = amounts
    left, right = totals
    if left.signal_nominal_micro and right.signal_nominal_micro:
        contribution = Fraction(lpart.quote_move_micro * BASIS, left.signal_nominal_micro) - Fraction(
            rpart.quote_move_micro * BASIS, right.signal_nominal_micro,
        )
    else:
        contribution = None
    return {**_format_money(lpart, rpart),
            "quote_move_contribution_bp_on_book_bases": str(contribution) if contribution is not None else None}


def _amount(fill, quantity):
    return fill.money(quantity) if fill is not None else Money()


def _pair_row(key, a, b, opposite):
    day, security, side = key
    lq, rq = (abs(fill.filled) if fill is not None else 0 for fill in (a, b))
    same = a is not None and b is not None
    common = min(lq, rq) if same else 0
    part = "same_side_quantity" if same else "opposite_side" if opposite else "different_security"
    lc, rc = _amount(a, common), _amount(b, common)
    lr, rr = _amount(a, lq - common), _amount(b, rq - common)
    signal = a.signal if a is not None else b.signal if b is not None else None
    row = {
        "date": day, "signal": signal, "security_id": security, "side": side,
        "left_order_change": a.action if a else None, "right_order_change": b.action if b else None,
        "left_filled_signed": a.filled if a else None, "right_filled_signed": b.filled if b else None,
        "common_quantity": common, "left_remainder_quantity": lq - common, "right_remainder_quantity": rq - common,
        "remainder_kind": part, "opposite_sides": opposite,
        "left_signal_mark_cents": a.mark if a else None, "right_signal_mark_cents": b.mark if b else None,
        "left_close_cents": a.close if a else None, "right_close_cents": b.close if b else None,
        "left_required_exit": a.required_exit if a else None, "right_required_exit": b.required_exit if b else None,
        **lc.fields("common_left_"), **rc.fields("common_right_"),
        **lr.fields("remainder_left_"), **rr.fields("remainder_right_"),
        "common_quote_move_diff_micro": lc.quote_move_micro - rc.quote_move_micro,
        "remainder_quote_move_diff_micro": lr.quote_move_micro - rr.quote_move_micro,
        **_format_money(lc + lr, rc + rr),
    }
    return row, {"common": (lc, rc), part: (lr, rr)}


def _merge(acc, left, right):
    return acc[0] + left, acc[1] + right


def _source_check(left, right):
    if left is not None and right is not None:
        key = f"{left.date}/{left.security}"
        stop((left.signal, left.mark, left.close) == (right.signal, right.mark, right.close),
             key, "COMMON_DATE_PRICE_CONFLICT")


def compare_rows(left, right, year, left_model, right_model, dates):
    """Исполнения на заданных подтвержденных датах, отдельно от источника пути"""

    stop(year in YEARS and left_model in MODELS and right_model in MODELS and left_model != right_model,
         "pair", "EXPECTED_TWO_BOOKS_OF_ONE_START")
    if not dates:
        raise Issue("UNKNOWN", "pair/dates", "NO_COMMON_TRANSITION")
    stop(tuple(dates) == tuple(sorted(set(dates))) and all(iso_day(day, "date")[:4] == year for day in dates),
         "pair/dates", "INVALID_DATE_SCOPE")
    dates_set = set(dates)
    ls, rs = _index(left, year, left_model, dates_set), _index(right, year, right_model, dates_set)
    rows, opposite_keys = [], set()
    zeros = (Money(), Money())
    totals = zeros
    by_part = {part: zeros for part in PARTS}
    days = dict.fromkeys(dates, zeros)
    day_parts = defaultdict(lambda: dict.fromkeys(PARTS, zeros))
    for key in sorted(ls.keys() | rs.keys()):
        day, security, side = key
        a, b = ls.get(key), rs.get(key)
        reverse = day, security, "buy" if side == "sell" else "sell"
        opposite_peer = rs.get(reverse) if a is not None else ls.get(reverse)
        _source_check(a if a is not None else b, b if a is not None and b is not None else opposite_peer)
        opposite = opposite_peer is not None
        if opposite:
            opposite_keys.add((day, security))
        row, contributions = _pair_row(key, a, b, opposite)
        first = _amount(a, abs(a.filled)) if a else Money()
        second = _amount(b, abs(b.filled)) if b else Money()
        totals = _merge(totals, first, second)
        days[day] = _merge(days[day], first, second)
        for part, values in contributions.items():
            by_part[part] = _merge(by_part[part], *values)
            day_parts[day][part] = _merge(day_parts[day][part], *values)
        rows.append(row)

    combined = zeros
    for part in by_part.values():
        combined = _merge(combined, *part)
    if combined != totals:
        raise AssertionError("Суммы частей расходятся с исходными исполнениями")

    return {
        "status": "OK", "year": year, "pair": f"{left_model}-{right_model}", "through": dates[-1],
        "transitions": len(dates), "rows": rows,
        "totals": {**_format_money(*totals), "order_keys": len(rows), "opposite_date_security": len(opposite_keys)},
        "by_part": {name: _part_fields(part, totals) for name, part in by_part.items()},
        "daily": [{"date": date, **_format_money(*values),
                   **{f"{part}_quote_move_diff_micro": amounts[0].quote_move_micro - amounts[1].quote_move_micro
                      for part, amounts in day_parts[date].items()}}
                  for date, values in days.items()],
    }
