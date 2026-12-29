"""Датированная сверка выпусков с последними сообщениями CTA"""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction


KEY = ("year", "signal", "date", "security_id")
NYSE = {"N", "NYSE"}
KINDS = ("cons", "part")
SCHEMAS = {"legacy", "pillar", "transition"}
_CLOCK = re.compile(r"([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]+))?\Z")
_SEQUENCE = re.compile(r"([0-9]+)(?:\.([0-9]+))?\Z")
_PRICE = re.compile(r"[0-9]+(?:\.[0-9]+)?\Z")


class StudyStop(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.key = key


def require(condition, key, reason):
    if not condition:
        raise StudyStop(key, reason)


def key(row):
    return tuple(row[name] for name in KEY)


def identity(row):
    return {name: row[name] for name in KEY}


def unique(rows, get_key):
    result = {}
    for row in rows:
        row_key = get_key(row)
        require(row_key not in result, row_key, "DUPLICATE_KEY")
        result[row_key] = row
    return result


def label(value):
    return value.strip() if value.strip(" _") else ""


def uint(value):
    return int(value) if value.isascii() and value.isdecimal() else None


def nominal(value):
    """Точная цена из напечатанного поля CTA"""
    return Fraction(value) if _PRICE.fullmatch(value) else None


def number(exact):
    if exact is None:
        return ""
    exact = Fraction(exact)
    with localcontext() as context:
        context.prec = 40
        return f"{Decimal(exact.numerator) / Decimal(exact.denominator):.6f}"


def version_rank(row):
    time = _CLOCK.fullmatch(row["time"].strip(" _"))
    sequence = _SEQUENCE.fullmatch(row["sequence"].strip(" _"))
    line = uint(row["line"])
    if time is None or sequence is None or line is None or line <= 0:
        return None
    hours, minutes, seconds = (int(value) for value in time.groups()[:3])
    if hours >= 24 or minutes >= 60 or seconds >= 60:
        return None
    subsecond = Fraction(f"0.{time[4]}") if time[4] else Fraction(0)
    return hours * 3600 + minutes * 60 + seconds + subsecond, int(sequence[1]), int(sequence[2] or 0), line


@dataclass
class Pair:
    schema: str
    reason: str
    con: dict | None
    part: dict | None
    versions: dict
    price_usd: str = ""
    venue_evidence: str = "UNKNOWN"


def _state(status, iteration=None, count=None):
    return {"version_status": status, "version_iteration": iteration, "stream_suffix_messages": count}


def _scoped_messages(rows, schema):
    groups, version_states = defaultdict(list), {}
    for row in rows:
        kind, suffix = row["kind"], label(row["suffix"])
        line = row["line"]
        if kind not in KINDS:
            version_states[line] = _state("UNKNOWN_MESSAGE_KIND")
        elif schema == "legacy" and (label(row["network"]) != "A" or suffix not in ("", "XD")):
            version_states[line] = _state("OUTSIDE_LEGACY_ROUTE")
        else:
            groups[kind, suffix].append(row)
    return groups, version_states


def _latest(groups, version_states):
    latest = {kind: {} for kind in KINDS}
    unresolved = False
    for (kind, suffix), rows in groups.items():
        ranked = [(version_rank(row), row) for row in rows]
        if any(rank is None for rank, _ in ranked):
            unresolved = True
            version_states.update({row["line"]: _state("UNKNOWN_VERSION_ORDER", count=len(rows)) for row in rows})
            continue
        ordered = sorted(((rank, row) for rank, row in ranked if rank is not None), key=lambda item: item[0])
        latest[kind][suffix] = ordered[-1]
        for iteration, (_, row) in enumerate(ordered, 1):
            status = "LATEST_IN_STREAM_SUFFIX" if iteration == len(ordered) else "SUPERSEDED"
            version_states[row["line"]] = _state(status, iteration, len(ordered))
    return latest, unresolved


def pair(rows):
    """Сохраняет последние сообщения и область свидетельства даже при отказе пары"""
    if not rows:
        return Pair("UNKNOWN", "NO_EXACT_SYMBOL_IN_CTA_PROJECTION", None, None, {})
    schemas = {row["schema"] for row in rows}
    if len(schemas) != 1 or not schemas <= SCHEMAS:
        return Pair("UNKNOWN", "UNSUPPORTED_OR_MIXED_SCHEMA", None, None, {row["line"]: _state("SCHEMA_UNKNOWN") for row in rows})
    schema = next(iter(schemas))
    groups, states = _scoped_messages(rows, schema)
    latest, unresolved = _latest(groups, states)
    con_stream, part_stream = latest["cons"], latest["part"]
    con_head = max(con_stream.values(), key=lambda item: item[0])[1] if con_stream else None
    part_head = max(part_stream.values(), key=lambda item: item[0])[1] if part_stream else None
    suffixes = con_stream.keys() & part_stream.keys()
    result = Pair(schema, "", con_head, part_head, states)
    if unresolved:
        result.reason = "VERSION_ORDER_UNKNOWN"
    elif not groups:
        result.reason = "NO_ELIGIBLE_SCHEMA_ROUTE"
    elif con_head is None or part_head is None:
        result.reason = "MISSING_CONSOLIDATED_OR_PARTICIPANT"
    elif not suffixes:
        result.reason = "SUFFIX_MISMATCH"
    elif len(suffixes) != 1:
        result.reason = "MULTIPLE_COMMON_SUFFIXES"
    else:
        suffix = next(iter(suffixes))
        if label(con_head["suffix"]) != suffix or label(part_head["suffix"]) != suffix:
            result.reason = "LATER_MESSAGE_USES_DIFFERENT_SUFFIX"
        else:
            _verify_pair(result)
    return result


def _verify_pair(result):
    con, part = result.con, result.part
    if con is None or part is None:
        raise ValueError("Для проверки нужны оба сообщения")
    if result.schema != "legacy" and label(con["primary"]) not in NYSE:
        result.reason = "LATEST_PRIMARY_VENUE_NOT_CONFIRMED"
        return
    if label(part["venue"]) not in NYSE:
        result.reason = "LATEST_PARTICIPANT_NOT_NYSE"
        return
    result.venue_evidence = "LEGACY_NYSE_PARTICIPANT_ONLY" if result.schema == "legacy" else "NYSE_PRIMARY_AND_PARTICIPANT"
    if label(con["prior"]) or label(part["prior"]):
        result.reason = "PRIOR_CLOSE_PRESENT"
        return
    con_price, part_price = nominal(con["last"]), nominal(part["last"])
    con_volume, part_volume = uint(con["volume"]), uint(part["volume"])
    if con_price is None or part_price is None or con_price <= 0 or part_price <= 0:
        result.reason = "LATEST_PRICE_ABSENT_OR_NONPOSITIVE"
    elif con_volume is None or part_volume is None or con_volume <= 0 or part_volume <= 0:
        result.reason = "LATEST_VOLUME_ABSENT_OR_NONPOSITIVE"
    elif con_price != part_price:
        result.reason = "CONSOLIDATED_AND_PARTICIPANT_PRICES_DIFFER"
    elif con_volume < part_volume:
        result.reason = "PARTICIPANT_VOLUME_EXCEEDS_CONSOLIDATED"
    else:
        result.price_usd = con["last"]
        result.reason = "COMPARABLE_CONDITIONAL_PAIR"


def compare(reference_cents, cta_usd):
    """Разность S04 минус CTA с точной проверкой границы в один цент"""
    if reference_cents is None or not cta_usd:
        return "UNKNOWN", None, None
    benchmark = nominal(cta_usd)
    if benchmark is None or benchmark <= 0:
        raise ValueError("Сравнительная цена CTA должна быть положительной")
    difference = Fraction(reference_cents, 100) - benchmark
    if difference == 0:
        status = "EXACT"
    elif abs(difference) <= Fraction(1, 100):
        status = "WITHIN_CENT"
    else:
        status = "CONFLICT"
    return status, difference, difference * 10000 / benchmark


def route(reason, comparison, bucket):
    if bucket == "STOP":
        return "DATED_LISTING_DIRECTORY_AND_PRIMARY_VENUE_OFFICIAL_CLOSE", "FILE_SCHEMA_OR_HEADER_AND_OFFICIAL_CLOSE"
    if bucket == "NO_LINK":
        return "HISTORICAL_LISTING_DIRECTORY", "DATED_SECURITY_SYMBOL_CLASS_AND_PRIMARY_LISTING"
    if comparison in ("CONFLICT", "WITHIN_CENT"):
        return "PRIMARY_VENUE_OFFICIAL_CLOSE_AND_S04_NOMINAL_REFERENCE", "QUOTE_PRECISION_AND_NOMINAL_SCALE"
    if reason == "NO_EXACT_SYMBOL_IN_CTA_PROJECTION":
        return "DATED_LISTING_DIRECTORY_AND_PRIMARY_VENUE_OFFICIAL_CLOSE", "DATED_LISTING_AND_APPLICABLE_TAPE"
    if reason == "REFERENCE_PRICE_MISSING":
        return "APPROVED_S04_NOMINAL_REFERENCE", "DATED_NOMINAL_REFERENCE_PRICE"
    return "PRIMARY_VENUE_OFFICIAL_CLOSE_AND_HISTORICAL_LISTING_DIRECTORY", "DATED_OFFICIAL_CLOSE_AND_SECURITY_CLASS"
