"""Структурная зависимость от цены на одной дате и условный нижний лимит R85"""

import importlib.util
from fractions import Fraction
from pathlib import Path


UNKNOWN = "UNKNOWN"
_GROUP = {(True, True): "KEEP", (True, False): "NEW", (False, True): "EXIT", (False, False): "OLD"}
_HISTORY_FIELDS = {"previous_active", "previously_seen"}


def _previous_feed():
    path = Path(__file__).resolve().parents[3] / "r83/results/sol_4/feed.py"
    spec = importlib.util.spec_from_file_location("r83_sol4_price_feed", path)
    if spec is None or spec.loader is None:
        raise ImportError("Не загружена проверка ценового среза R83")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_feed = _previous_feed()


def _stop(key, reason):
    return {"status": "STOP", "issues": [{"key": key, "reason": reason}]}


def _codes(value):
    if not isinstance(value, list) or not all(isinstance(code, str) and code and code == code.strip() for code in value):
        return None
    unique = set(value)
    return unique if len(unique) == len(value) else None


def _need(phase, first, group, mandatory, position, order):
    if mandatory:
        return "ACTIVE_MARK_ON_REACHABLE_SIGNAL"
    if group == "OLD":
        return "NO_DEPENDENCY_IN_REACHED_PHASE"
    if group == "EXIT" and phase == "CLOSE" and not first:
        return "POSITIVE_REMAINDER_AFTER_REQUIRED_EXIT"
    if position and order:
        return "POSITIVE_INCOMING_POSITION_OR_SUBMITTED_ORDER"
    return "POSITIVE_INCOMING_POSITION" if position else "SUBMITTED_ORDER"


def select(query):
    """Проверить и классифицировать наблюдения одной фазы одной даты"""
    if not isinstance(query, dict) or set(query) != _feed.QUERY_FIELDS | _HISTORY_FIELDS:
        return _stop("query", "INVALID_R85_QUERY")
    snapshot = _feed.select({key: value for key, value in query.items() if key not in _HISTORY_FIELDS})
    if snapshot["status"] != "OK":
        return snapshot
    previous = _codes(query["previous_active"])
    seen = _codes(query["previously_seen"])
    first_window = query["schedule"]["slot"] == "1"
    if previous is None or len(previous) != (0 if first_window else 16):
        return _stop("previous_active", "INVALID_PREVIOUS_COMPOSITION")
    if seen is None or not previous <= seen or (first_window and seen):
        return _stop("previously_seen", "INVALID_CUMULATIVE_COMPOSITION")
    active = set(snapshot["active"])
    payload = snapshot["payload"]
    expected = active | seen
    observed = set(payload["ids"])
    if expected - observed:
        return _stop(min(expected - observed), "MISSING_CUMULATIVE_KEY")
    if observed - expected:
        return _stop(min(observed - expected), "EXTRA_CUMULATIVE_KEY")
    records = {row["security_id"]: row for row in query["rows"]}
    phase = query["phase"].upper()
    first_close = phase == "CLOSE" and snapshot["date"] == query["schedule"]["next_session"]
    before_packet_or_fill = phase == "MARK" or first_close
    rows = []
    for code in payload["ids"]:
        in_active, in_previous = code in active, code in previous
        in_union = in_active or in_previous
        group = _GROUP[in_active, in_previous]
        incoming = in_previous if before_packet_or_fill else in_union
        order = before_packet_or_fill and in_union
        mandatory = phase == "MARK" and in_active
        rows.append({"year": snapshot["year"], "signal": snapshot["signal"], "date": snapshot["date"], "phase": phase,
                     "security_id": code, "group": group, "first": int(first_close), "incoming_possible": int(incoming),
                     "order_possible": int(order), "price_possible": int(mandatory or incoming or order),
                     "missing": int(code in payload["missing"]), "reason": records[code]["reason"],
                     "source_status": records[code]["status"], "mandatory_active_mark": int(mandatory),
                     "need_condition": _need(phase, first_close, group, mandatory, incoming, order)})
    return {"status": "OK", "coverage": rows, "cents": payload["cents"]}


def exit_limit(mark_cents, close_cents):
    """Условие продажи по двум подтвержденным ценам без допущения о позиции"""
    for name, value in (("mark", mark_cents), ("close", close_cents)):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError(f"Неверная условная цена {name}")
    limit = (95 * mark_cents + 99) // 100 if mark_cents is not None else None
    result = {"mark_cents": mark_cents if mark_cents is not None else UNKNOWN,
              "close_cents": close_cents if close_cents is not None else UNKNOWN,
              "limit_cents": limit if limit is not None else UNKNOWN,
              "price_test": UNKNOWN, "gap_bp": UNKNOWN,
              "one_cent_bp": str(Fraction(10_000, close_cents)) if close_cents is not None else UNKNOWN,
              "first_adverse_cents": UNKNOWN, "first_refused_price_cents": UNKNOWN, "first_refusal_bp": UNKNOWN,
              "refusal_step_status": "PRICE_PAIR_UNKNOWN"}
    if close_cents is None or limit is None:
        return result
    gap = close_cents - limit
    result.update(price_test="INSIDE" if gap >= 0 else "OUTSIDE", gap_bp=str(Fraction(10_000 * gap, close_cents)))
    if gap < 0:
        result.update(first_adverse_cents=0, first_refused_price_cents=close_cents, first_refusal_bp="0",
                      refusal_step_status="ALREADY_OUTSIDE")
    elif limit > 1:
        result.update(first_adverse_cents=gap + 1, first_refused_price_cents=limit - 1,
                      first_refusal_bp=str(Fraction(10_000 * (gap + 1), close_cents)), refusal_step_status="DEFINED")
    else:
        result["refusal_step_status"] = "NO_POSITIVE_PRICE_BELOW_LIMIT"
    return result
