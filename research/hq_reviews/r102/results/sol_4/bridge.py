"""Датированные связи архивной серии, наблюдения цены и устойчивого выпуска."""

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r101.results.sol_4.universe import (
    US_EXCHANGES, as_of_universe, iso_day, required_text, utc_timestamp,
)

PRICE_BASES = {"RAW_NOMINAL", "SPLIT_ADJUSTED", "TOTAL_RETURN_ADJUSTED"}
DOCUMENTS = {"LISTING_NOTICE", "SECURITY_MASTER_NOTICE", "EXCHANGE_TRADING_STATUS"}


def latest_visible(rows, key_fields, cutoff, *, evidence_required=False):
    latest = {}
    seen = set()
    for row in rows:
        available = utc_timestamp(required_text(row, "available_at_utc"))
        if available >= cutoff:
            continue
        if evidence_required:
            evidence_stamp = row.get("evidence_available_at_utc")
            if evidence_stamp is None or utc_timestamp(evidence_stamp) >= cutoff:
                continue
            if row.get("evidence_kind") not in DOCUMENTS or not row.get("evidence_id"):
                continue
            required_text(row, "evidence_id")
        key = tuple(required_text(row, field) for field in key_fields)
        version = key, available
        if version in seen:
            raise ValueError(f"дубликат доступной версии {key}")
        seen.add(version)
        if key not in latest or available > latest[key][0]:
            latest[key] = available, row
    return [row for _, row in latest.values()]


def effective_on(row, day):
    start = iso_day(required_text(row, "valid_from"))
    if "valid_to" not in row:
        raise ValueError("нет поля правой границы")
    raw_end = row["valid_to"]
    end = None if raw_end is None else iso_day(raw_end)
    if end is not None and end <= start:
        raise ValueError("обратный или пустой период")
    return start <= day and (end is None or day < end)


def active_links(versions, day, cutoff):
    result = defaultdict(list)
    for row in latest_visible(versions, ("source_id", "series", "link_id"), cutoff, evidence_required=True):
        if effective_on(row, day):
            result[row["source_id"], row["series"]].append(row)
    return result


def active_quotes(versions, day, cutoff):
    dated = (
        row for row in versions
        if utc_timestamp(required_text(row, "available_at_utc")) < cutoff
        and iso_day(required_text(row, "session_date")) == day
    )
    return {
        (row["source_id"], row["series"]): row
        for row in latest_visible(dated, ("source_id", "series"), cutoff)
    }


def canonical_classes(records, active, day, cutoff):
    return {
        row["security_id"]: required_text(row, "class_id")
        for row in latest_visible(records, ("interval_id",), cutoff)
        if row["security_id"] in active and effective_on(row, day) and row.get("class_id") is not None
    }


def link_diagnosis(candidates, registry, classes):
    if not candidates:
        return "UNKNOWN", "NO_DATED_DOCUMENT", None
    if len(candidates) != 1:
        return "STOP", "OVERLAPPING_LINKS", None
    link = candidates[0]
    state = link.get("state")
    identity = link.get("security_id")
    member = registry.get(identity)
    if state == "CONFLICT":
        return "STOP", "IDENTIFIER_CONFLICT", link
    if state == "NO_ACTIVE_LISTING":
        if (link["evidence_kind"] != "EXCHANGE_TRADING_STATUS" or not identity
                or link.get("primary_exchange") not in US_EXCHANGES):
            return "UNKNOWN", "INSUFFICIENT_ABSENCE_EVIDENCE", link
        if member is not None:
            return "STOP", "ABSENCE_CONTRADICTS_ACTIVE_REGISTER", link
        return "ABSENT_DOCUMENTED", "EXCHANGE_CONFIRMED_ABSENCE", link
    if state != "LINKED":
        return "STOP", "UNSUPPORTED_LINK_STATE", link
    if member is None:
        return "UNKNOWN", "NO_ACTIVE_REGISTER_EVIDENCE", link
    expected = {
        "issuer_id": member["issuer_id"], "primary_exchange": member["exchange"],
        "share_class": "COMMON", "class_id": classes.get(identity),
    }
    if any(link.get(field) is None or value is None for field, value in expected.items()):
        return "UNKNOWN", "INCOMPLETE_IDENTITY_EVIDENCE", link
    if any(link[field] != value for field, value in expected.items()):
        return "STOP", "ISSUER_CLASS_OR_VENUE_MISMATCH", link
    return "OK", "DATED_IDENTITY_SUPPORTED", link


def quote_diagnosis(link_status, link, quote):
    if link_status != "OK" or quote is None:
        return "UNKNOWN", link_status, None
    if link is None:
        raise ValueError("нет доказанной связи для цены")
    if any(not quote.get(field) for field in ("observation_id", "price_basis", "venue", "unit")):
        return "UNKNOWN", link_status, "INCOMPLETE_QUOTE_PROVENANCE"
    for field in ("observation_id", "price_basis", "venue", "unit"):
        required_text(quote, field)
    if (quote["venue"] != link["primary_exchange"] or quote["price_basis"] not in PRICE_BASES
            or quote.get("unit") != "USD_PER_SHARE"):
        return "STOP", "STOP", "QUOTE_VENUE_OR_SCALE_MISMATCH"
    return "CONDITIONAL_ONLY", link_status, None


def validate_bridge(registry_versions, link_versions, quote_versions, requested_keys, signal_date, cutoff_at_utc):
    """Проверить связь и происхождение отметки. Входы должны содержать весь видимый срез источника."""
    keys = list(requested_keys)
    if any(len(key) != 2 or not all(key) for key in keys) or len(keys) != len(set(keys)):
        raise ValueError("пустой или повторный ключ запроса")
    cutoff = utc_timestamp(cutoff_at_utc)
    day = iso_day(signal_date)
    register = list(registry_versions)
    snapshot = as_of_universe(register, signal_date, cutoff_at_utc)
    members = {row["security_id"]: row for row in snapshot["members"]}
    classes = canonical_classes(register, members, day, cutoff)
    links = active_links(link_versions, day, cutoff)
    quotes = active_quotes(quote_versions, day, cutoff)
    observations = defaultdict(set)
    reports = {}
    for key in sorted(set(keys) | links.keys() | quotes.keys()):
        link_status, reason, link = link_diagnosis(links[key], members, classes)
        quote = quotes.get(key)
        price_status, status, quote_reason = quote_diagnosis(link_status, link, quote)
        link = link or {}
        quote = quote or {}
        if link_status == "OK" and quote.get("observation_id"):
            observations[key[0], quote["observation_id"]].add(link["security_id"])
        reports[key] = {
            "signal_date": signal_date, "source_id": key[0], "series": key[1],
            "status": status, "link_status": link_status, "reason": quote_reason or reason,
            "security_id": link.get("security_id"), "issuer_id": link.get("issuer_id"),
            "class_id": link.get("class_id"), "primary_exchange": link.get("primary_exchange"),
            "evidence_id": link.get("evidence_id"), "evidence_kind": link.get("evidence_kind"),
            "link_available_at_utc": link.get("available_at_utc"),
            "evidence_available_at_utc": link.get("evidence_available_at_utc"),
            "observation_id": quote.get("observation_id"), "quote_venue": quote.get("venue"),
            "price_basis": quote.get("price_basis"), "quote_available_at_utc": quote.get("available_at_utc"),
            "price_status": price_status, "order_status": "STOP", "actual_execution_status": "UNKNOWN",
        }
    for key, row in reports.items():
        observation = row["observation_id"]
        if len(observations.get((key[0], observation), ())) > 1:
            row.update(status="STOP", reason="SHARED_QUOTE_DIFFERENT_ISSUES", price_status="STOP")
    return [reports[key] for key in sorted(keys)]
