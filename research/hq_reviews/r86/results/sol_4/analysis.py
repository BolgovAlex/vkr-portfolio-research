"""Сверка фаз одного дня и серии пропусков разрешенной проекции R86"""

from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction


PHASES = ("CLOSE", "MARK")
KEY = ("year", "signal", "date", "security_id")
GROUPS = ("KEEP", "NEW", "EXIT", "OLD")
EVIDENCE = "PRIMARY_VENUE_OFFICIAL_CLOSE|DATED_SECURITY_VENUE_MAPPING|SESSION_TIMESTAMP_AND_ZONE|UNADJUSTED_USD_PER_SHARE"


class StudyStop(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.key = key


def require(condition, key, reason):
    if not condition:
        raise StudyStop(key, reason)


def key(row, phase=None):
    values = tuple(row[name] for name in KEY)
    return values + (phase,) if phase is not None else values


def identity(row):
    return {name: row[name] for name in KEY}


def unique(rows, get_key):
    result = {}
    for row in rows:
        row_key = get_key(row)
        require(row_key not in result, row_key, "DUPLICATE_KEY")
        result[row_key] = row
    return result


def cents(value, location):
    if value == "":
        return None
    require(isinstance(value, str) and value.isascii() and value.isdecimal(), location, "INVALID_CENTS")
    price = int(value)
    require(price > 0, location, "NONPOSITIVE_CENTS")
    return price


def number(value):
    if value is None:
        return ""
    exact = Fraction(value)
    with localcontext() as context:
        context.prec = 40
        return f"{Decimal(exact.numerator) / Decimal(exact.denominator):.6f}"


def quote_index(rows, phase):
    result = {}
    for raw in rows:
        date = raw["signal"] if phase == "MARK" else raw["date"]
        row = dict(raw, date=date)
        row_key = key(row, phase)
        session_key = row["year"], date, row["security_id"]
        require(session_key not in result, row_key, "DUPLICATE_PHASE_DATE_SECURITY")
        quote = cents(row["cents"], row_key)
        require(row["status"] in ("CONDITIONAL", "UNKNOWN", "STOP") and bool(row["reason"]), row_key, "INVALID_PRICE_STATUS")
        if row["status"] == "CONDITIONAL":
            require(quote is not None and row["rows"] == "1", row_key, "UNCONFIRMED_CONDITIONAL_PRICE")
        else:
            require(quote is None, row_key, "PRICE_WITH_UNCONFIRMED_STATUS")
        result[session_key] = dict(row, phase=phase, price=quote)
    return result


def relative_bp(price, reference):
    return Fraction(10_000 * (price - reference), reference) if price is not None and reference is not None else None


def comparison(candidate, other):
    if other is None:
        return "NO_OTHER"
    if candidate is None:
        return "OTHER_ONLY"
    return "EXACT" if candidate == other else "CONFLICT"


def scale_evidence(recovery):
    """Использует только отметки проекции S04 о шкале"""
    factor = recovery["factor"]
    if factor:
        location = key(recovery, recovery["kind"])
        try:
            factor = Fraction(factor)
        except (ValueError, ZeroDivisionError) as error:
            raise StudyStop(location, "INVALID_S04_FACTOR") from error
        require(factor > 0, location, "NONPOSITIVE_S04_FACTOR")
    if recovery["basis_failure"] == "1" or (factor and factor != 1):
        return "S04_BASIS_FLAG"
    if recovery["source_status"] == "unresolved_price_basis":
        return "S04_UNRESOLVED_BASIS"
    if recovery["result"] == "CASH_ONLY":
        return "S04_CHECKED"
    return "UNKNOWN"


def phase_frames(index):
    frames = {}
    for (year, date, _), row in index.items():
        frame = year, date
        require(frames.setdefault(frame, row["signal"]) == row["signal"], key(row, row["phase"]), "MULTIPLE_SIGNALS_IN_PHASE")
    return frames


def paired_observations(closes, marks):
    """Пересечение ключей двух фаз и знаменатели их объединения на общих датах"""
    close_frames, mark_frames = phase_frames(closes), phase_frames(marks)
    shared_dates = close_frames.keys() & mark_frames.keys()
    rows = []
    denominators = defaultdict(Counter)
    counts = {(True, True): "KEEP", (False, True): "NEW", (True, False): "EXIT", (False, False): "OLD"}
    for session_key in sorted(closes.keys() | marks.keys()):
        year, date, _ = session_key
        if (year, date) not in shared_dates:
            continue
        close = closes.get(session_key)
        mark = marks.get(session_key)
        close_active = bool(close and close["ordinal"])
        mark_active = bool(mark and mark["ordinal"])
        group = counts[close_active, mark_active]
        universe = denominators[year, group]
        universe["union_keys"] += 1
        if close is None or mark is None:
            universe["mark_only_keys" if close is None else "close_only_keys"] += 1
            continue
        universe["paired_keys"] += 1
        old_price, new_price = close["price"], mark["price"]
        both = old_price is not None and new_price is not None
        if both:
            available = "BOTH_KNOWN"
        elif old_price is not None:
            available = "CLOSE_ONLY_KNOWN"
        elif new_price is not None:
            available = "MARK_ONLY_KNOWN"
        else:
            available = "NEITHER_KNOWN"
        rows.append({**identity(close), "phase": "CLOSE", "mark_signal": mark["signal"], "group": group,
                     "close_active": int(close_active), "mark_active": int(mark_active),
                     "close_cents": old_price, "mark_cents": new_price, "availability": available,
                     "close_reason": close["reason"], "mark_reason": mark["reason"],
                     "comparison": comparison(old_price, new_price) if both else "UNKNOWN",
                     "close_minus_mark_cents": old_price - new_price if both else None,
                     "close_minus_mark_bp": relative_bp(old_price, new_price)})
    return rows, denominators, shared_dates


def gap_rows(recovery, closes, marks):
    """Сверка кандидата только с исходной ценой другого ключа фазы"""
    indexes = {"CLOSE": closes, "MARK": marks}
    frames = {phase: phase_frames(index) for phase, index in indexes.items()}
    rows = []
    for row in recovery:
        phase = row["kind"]
        other_phase = "MARK" if phase == "CLOSE" else "CLOSE"
        row_key = key(row, phase)
        own = indexes[phase].get((row["year"], row["date"], row["security_id"]))
        require(own is not None and own["signal"] == row["signal"], row_key, "GAP_KEY_OUTSIDE_PHASE")
        require(own["price"] is None and own["reason"] == row["reason"], row_key, "GAP_DIFFERS_FROM_ORIGINAL")
        other = indexes[other_phase].get((row["year"], row["date"], row["security_id"]))
        other_signal = frames[other_phase].get((row["year"], row["date"]), "")
        price = other["price"] if other is not None else None
        candidate = cents(row["candidate_cents"], row_key)
        if other is not None:
            other_reason = other["reason"]
        else:
            other_reason = "OTHER_SECURITY_NOT_LISTED" if other_signal else "NO_OTHER_PHASE_ON_DATE"
        result = comparison(candidate, price)
        rows.append({**identity(row), "phase": phase, "other_phase_cents": price, "candidate_cents": candidate, "comparison": result,
                     "other_phase": other_phase, "other_signal": other_signal, "other_status": other["status"] if other else "UNKNOWN",
                     "other_reason": other_reason, "candidate_minus_other_cents": candidate - price if candidate is not None and price is not None else None,
                     "candidate_minus_other_bp": relative_bp(candidate, price), "original_status": own["status"],
                     "original_reason": own["reason"], "projection_status": row["source_status"] or "UNKNOWN", "recovery": row["result"],
                     "scale_evidence": scale_evidence(row), "s04_factor": row["factor"], "s04_basis_failure": row["basis_failure"],
                     "s04_cash_failure": row["cash_failure"], "focus": int(row["focus"]),
                     "independent_close": "UNKNOWN"})
    return rows


def close_runs(closes, sessions, focus_keys):
    """Разрывает серию на каждом промежуточном торговом дне без пропуска по коду"""
    trading_index = {(year, date): index for year, dates in sessions.items() for index, date in enumerate(dates)}
    runs = []
    last = {}
    for row in sorted(closes.values(), key=lambda item: (item["year"], item["security_id"], item["date"])):
        if row["price"] is not None:
            continue
        year, code = row["year"], row["security_id"]
        step = trading_index[year, row["date"]]
        previous = last.get((year, code))
        if previous is None or step != previous[0] + 1:
            run = {**identity(row), "phase": "CLOSE", "end_date": row["date"], "end_signal": row["signal"], "sessions": 0,
                   "absent_keys": 0, "basis_keys": 0, "focus_keys": 0, "ends_on_last_session": 0}
            runs.append(run)
        else:
            run = previous[1]
        run["end_date"], run["end_signal"] = row["date"], row["signal"]
        run["sessions"] += 1
        run["absent_keys"] += row["reason"] == "ABSENT"
        run["basis_keys"] += row["reason"] == "BASIS"
        run["focus_keys"] += key(row, "CLOSE") in focus_keys
        run["ends_on_last_session"] = int(step == len(sessions[year]) - 1)
        last[year, code] = step, run
    return runs


def independent_queue(gaps, recovery, coverage):
    rows = []
    for gap in gaps:
        if not gap["focus"]:
            continue
        row_key = key(gap, gap["phase"])
        source = recovery[row_key]
        admitted = source["result"] == "CASH_ONLY"
        rows.append({**identity(gap), "phase": gap["phase"], "group": coverage[row_key]["group"],
                     "candidate_cents": gap["candidate_cents"], "conditional_cents": cents(source["conditional_cents"], row_key),
                     "other_phase_cents": gap["other_phase_cents"], "other_signal": gap["other_signal"], "comparison": gap["comparison"],
                     "scale_evidence": gap["scale_evidence"], "recovery": source["result"], "required_independent_evidence": EVIDENCE,
                     "scale_reconciliation_required": int(not admitted),
                     "scale_evidence_needed": "VERIFY_S04_NOMINAL_BASIS_AND_CASH_FILTER" if not admitted else "S04_CHECKED",
                     "independent_close": "UNKNOWN"})
    return rows
