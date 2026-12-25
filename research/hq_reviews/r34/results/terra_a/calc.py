"""Условные границы продажи выбывших позиций без чтения рыночных файлов"""

from fractions import Fraction


FROZEN_FIELDS = (
    "model", "signal", "security_id", "symbol", "shares", "mark_usd",
    "sell_limit_cents", "authorization",
)
SCENARIO_FIELDS = FROZEN_FIELDS + (
    "scenario", "price_date", "source_status", "admissible", "source_reason",
    "price_status", "price_reason", "first_price_usd", "last_admissible_bps",
    "first_inadmissible_bps", "decline_bps", "scenario_price_usd",
    "limit_relation", "required_first_shares", "worst_bps",
    "previous_first_shares", "previous_worst_bps",
    "same_price_full_depth_requirement", "depth_assumption", "observed_depth",
    "actual_execution", "actual_slippage", "scope",
)
CASE_FIELDS = (
    "case", "side", "quantity", "first_price_usd", "limit_price_usd",
    "first_depth", "total_depth", "required_first_shares", "worst_bps",
    "previous_first_shares", "previous_worst_bps", "full_coverage_status",
    "modeled_covered_shares", "modeled_uncovered_shares",
    "partial_worst_average_usd", "partial_worst_bps", "full_worst_average_usd",
    "full_threshold_status", "first_depth_status", "total_depth_status",
    "observed_depth", "actual_execution", "actual_slippage", "scope",
    "authorization",
)
UNKNOWN = "UNKNOWN"
SCENARIOS = ("baseline", "last_admissible", "first_inadmissible")


def _number(value, label):
    if value is None or isinstance(value, (bool, float)):
        raise ValueError(f"{label}: missing or inexact number")
    if isinstance(value, str) and (not value or value.strip() != value):
        raise ValueError(f"{label}: missing or padded number")
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise ValueError(f"{label}: invalid number") from error


def _positive_integer(value, label):
    result = _number(value, label)
    if result.denominator != 1 or result <= 0:
        raise ValueError(f"{label}: expected a positive integer")
    return result.numerator


def _text(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f"{key}: missing or invalid key")
    return value


def freeze_limits(exit_rows):
    """Зафиксировать лимиты по отметкам решения до работы с ценами марта"""
    result, seen, symbols = [], set(), {}
    for row in exit_rows:
        if not isinstance(row, dict):
            raise ValueError("exit row: expected a dictionary")
        model, signal, security_id, symbol = (
            _text(row, key) for key in ("model", "signal", "security_id", "symbol")
        )
        if model not in ("H", "B", "M") or signal != "2020-02-28":
            raise ValueError("exit row: model or signal outside R34")
        if _text(row, "authorization") != "NOT_GRANTED":
            raise ValueError("exit row: authorization must remain NOT_GRANTED")
        identity = (model, signal, security_id)
        if identity in seen:
            raise ValueError("exit row: duplicate model, signal and security_id")
        seen.add(identity)
        previous_symbol = symbols.setdefault((signal, security_id), symbol)
        if previous_symbol != symbol:
            raise ValueError("exit row: inconsistent symbol for security_id")
        shares = _positive_integer(row.get("shares"), "shares")
        mark = _number(row.get("mark_usd"), "mark_usd")
        if mark <= 0:
            raise ValueError("mark_usd: expected a positive number")
        cents = 95 * mark
        limit = -(-cents.numerator // cents.denominator)
        result.append(dict(zip(FROZEN_FIELDS, (
            model, signal, security_id, symbol, shares, row["mark_usd"],
            limit, "NOT_GRANTED",
        ))))
    return result


def _price(row, frozen):
    """Цена принимается только из полной и однозначно допущенной строки R25"""
    if row is None:
        return None, {"price_date": UNKNOWN, "source_status": UNKNOWN,
                      "admissible": UNKNOWN, "source_reason": UNKNOWN,
                      "price_status": UNKNOWN, "price_reason": "missing_or_duplicate_price"}
    if not isinstance(row, dict):
        raise ValueError("price row: expected a dictionary or None")
    metadata = {
        "price_date": row.get("date") or UNKNOWN,
        "source_status": row.get("source_status") or UNKNOWN,
        "admissible": row.get("admissible") or UNKNOWN,
        "source_reason": row.get("reason", UNKNOWN),
    }
    problems = []
    for field, expected in (
        ("signal", frozen["signal"]), ("date", "2020-03-02"),
        ("security_id", frozen["security_id"]),
        ("source_status", "conditional_nominal_vendor_close"),
        ("admissible", "OK"), ("cash_failure", "false"),
        ("basis_failure", "false"), ("unit", "USD"),
    ):
        if row.get(field) != expected:
            problems.append("invalid_" + field)
    try:
        if _positive_integer(row.get("source_rows"), "source_rows") != 1:
            problems.append("invalid_source_rows")
    except ValueError:
        problems.append("invalid_source_rows")
    try:
        if _number(row.get("share_factor_from_anchor"), "share_factor_from_anchor") != 1:
            problems.append("invalid_share_factor_from_anchor")
    except ValueError:
        problems.append("invalid_share_factor_from_anchor")
    try:
        source = _number(row.get("source_close_usd"), "source_close_usd")
        price = _number(row.get("admissible_close_usd"), "admissible_close_usd")
        if source <= 0 or price <= 0 or source != price:
            problems.append("invalid_close_pair")
    except ValueError:
        price = None
        problems.append("invalid_close_pair")
    metadata.update({"price_status": UNKNOWN if problems else "CONDITIONAL_ADMISSIBLE",
                     "price_reason": ";".join(problems) if problems else ""})
    return (None if problems else price), metadata


def scenarios(frozen_rows, price_by_security, r33_depth):
    """Три независимые условные точки на каждую книгу и выпуск"""
    frozen_rows = list(frozen_rows)
    checked = freeze_limits(frozen_rows)
    for supplied, expected in zip(frozen_rows, checked):
        if _positive_integer(supplied.get("sell_limit_cents"), "sell_limit_cents") != expected["sell_limit_cents"]:
            raise ValueError("frozen limit differs from the R25 mark-based limit")
    output = []
    for frozen in checked:
        price, metadata = _price(price_by_security.get(frozen["security_id"]), frozen)
        limit = Fraction(frozen["sell_limit_cents"], 100)
        last = first_bad = None
        if price is not None and price >= limit:
            last = (10000 * (price - limit) / price).__floor__()
            first_bad = last + 1
        for scenario in SCENARIOS:
            b = 0 if scenario == "baseline" and price is not None else (
                last if scenario == "last_admissible" else
                first_bad if scenario == "first_inadmissible" else None
            )
            point_price = None if b is None else price * (1 - Fraction(b, 10000))
            relation = (UNKNOWN if point_price is None else
                        "EQUAL" if point_price == limit else
                        "ABOVE" if point_price > limit else "BELOW")
            row = {**frozen, **metadata, "scenario": scenario,
                   "first_price_usd": price if price is not None else UNKNOWN,
                   "last_admissible_bps": last if last is not None else UNKNOWN,
                   "first_inadmissible_bps": first_bad if first_bad is not None else UNKNOWN,
                   "decline_bps": b if b is not None else UNKNOWN,
                   "scenario_price_usd": point_price if point_price is not None else UNKNOWN,
                   "limit_relation": relation, "required_first_shares": UNKNOWN,
                   "worst_bps": UNKNOWN, "previous_first_shares": UNKNOWN,
                   "previous_worst_bps": UNKNOWN, "same_price_full_depth_requirement": UNKNOWN,
                   "depth_assumption": UNKNOWN if point_price is None else "OUTSIDE_LIMIT",
                   "observed_depth": UNKNOWN, "actual_execution": UNKNOWN,
                   "actual_slippage": UNKNOWN, "scope": "TEST_ONLY"}
            if relation in ("EQUAL", "ABOVE"):
                bound = r33_depth.minimum("SELL", frozen["shares"], point_price, limit)
                for field in ("required_first_shares", "worst_bps", "previous_first_shares",
                              "previous_worst_bps", "same_price_full_depth_requirement"):
                    row[field] = bound[field] if bound[field] is not None else "NOT_APPLICABLE"
                row["depth_assumption"] = "CONDITIONAL_FULL_TO_LIMIT"
            output.append({field: row[field] for field in SCENARIO_FIELDS})
    return output


def cases(r33_depth):
    """Отдельные искусственные проверки глубины без заявок и движения счета"""
    examples = (
        ("one_share_short", 10, "100", "95", 9, 9),
        ("full_depth_above_10bps", 10, "100", "95", 9, 10),
        ("equal_limit_unknown_first", 10, "100", "100", None, 10),
        ("unknown_total_depth", 10, "100", "95", 4, None),
        ("exact_10bps", 10, "100", "99", 9, 10),
        ("one_share", 1, "100", "95", 1, 1),
    )
    output = []
    for name, quantity, first, limit, first_depth, total_depth in examples:
        bound = r33_depth.minimum("SELL", quantity, first, limit)
        covered = r33_depth.coverage("SELL", quantity, first, limit, first_depth, total_depth)
        row = {"case": name, "side": "SELL", "quantity": quantity,
               "first_price_usd": Fraction(first), "limit_price_usd": Fraction(limit),
               "first_depth": first_depth if first_depth is not None else UNKNOWN,
               "total_depth": total_depth if total_depth is not None else UNKNOWN,
               **bound, **covered}
        for field in CASE_FIELDS:
            if row.get(field) is None:
                row[field] = "NOT_APPLICABLE" if field in ("previous_first_shares", "previous_worst_bps") else UNKNOWN
        output.append({field: row[field] for field in CASE_FIELDS})
    return output
