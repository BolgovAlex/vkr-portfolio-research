"""Прием условий денежного события T из проверенного релиза эмитента"""

from datetime import date, datetime
from fractions import Fraction
from urllib.parse import urlparse


T = "T|2020-10-08"
ISSUE = "3"
ORIGIN = "2020-10-08"
UNKNOWN = "UNKNOWN"
PATCH_COLUMNS = (
    "case_id", "field", "old", "new", "unit", "status", "evidence_id", "known_at", "scope",
)
SOURCE_COLUMNS = ("case_id", "evidence_id", "url", "document_date", "locator", "fact", "sha256")
TERMS = {"rate_usd": "USD_per_historical_share", "due_date": "date", "record_date": "date"}
WIRE_CHANNELS = {"PR_NEWSWIRE", "BUSINESS_WIRE", "FULL_SYNDICATION"}


def _day(value):
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError(f"INVALID_R121_DATE: {value!r}")
    return parsed


def _value(field, text):
    if text in ("", UNKNOWN):
        return None
    if field != "rate_usd":
        return _day(text)
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"INVALID_T_RATE: {text!r}") from exc
    if value <= 0:
        raise ValueError(f"NONPOSITIVE_T_RATE: {text!r}")
    return value


def _checked_previous(previous):
    if not isinstance(previous, list):
        raise ValueError("PREVIOUS_PATCHES_MUST_BE_A_LIST")
    patches = {}
    for row in previous:
        if not isinstance(row, dict) or any(
            not isinstance(row.get(name), str) for name in PATCH_COLUMNS
        ):
            raise ValueError("INVALID_PREVIOUS_PATCH")
        key = row["case_id"], row["field"]
        status = row["status"]
        if not all(key) or key in patches:
            raise ValueError(f"INVALID_OR_DUPLICATED_PREVIOUS_PATCH: {key}")
        if status not in ("DOCUMENTED", UNKNOWN, "CONFLICT"):
            raise ValueError(f"INVALID_PREVIOUS_PATCH_STATUS: {key}")
        if status != "DOCUMENTED" and row["new"] != UNKNOWN:
            raise ValueError(f"PREVIOUS_VALUE_WITHOUT_EVIDENCE: {key}")
        if status == "DOCUMENTED" and any(row[k] in ("", UNKNOWN) for k in ("new", "evidence_id")):
            raise ValueError(f"PREVIOUS_DOCUMENTED_VALUE_MISSING: {key}")
        patches[key] = dict(row)
    return patches


def _release(row):
    """Отделяет неприменимый документ от ошибок структуры проверенных фактов"""
    keys = ("case_id", "issue", "model_origin", "issuer", "instrument", "channel", "status")
    if not isinstance(row, dict) or any(not isinstance(row.get(key), str) for key in keys):
        raise ValueError("INVALID_EVIDENCE_IDENTITY")
    if (
        (row["case_id"], row["issue"], row["model_origin"]) != (T, ISSUE, ORIGIN)
        or (row["issuer"], row["instrument"]) != ("AT&T Inc.", "COMMON")
        or row["channel"] not in WIRE_CHANNELS
        or row["status"] != "DOCUMENTED"
    ):
        return None

    text_fields = (*SOURCE_COLUMNS, "known_at", "unit")
    if any(not isinstance(row.get(key), str) for key in text_fields) or any(
        row[key] in ("", UNKNOWN) for key in ("evidence_id", "url", "locator", "fact")
    ):
        raise ValueError("MISSING_T_RELEASE_PROVENANCE")
    address = urlparse(row["url"])
    if address.scheme != "https" or not address.hostname or address.username is not None:
        raise ValueError("INVALID_T_RELEASE_URL")
    wire_domains = {"PR_NEWSWIRE": "prnewswire.com", "BUSINESS_WIRE": "businesswire.com"}
    domain = wire_domains.get(row["channel"])
    if domain and address.hostname != domain and not address.hostname.endswith("." + domain):
        return None
    if row["sha256"] != UNKNOWN and (
        len(row["sha256"]) != 64 or set(row["sha256"]) - set("0123456789abcdef")
    ):
        raise ValueError("INVALID_T_RELEASE_DIGEST")
    if row["unit"] != TERMS["rate_usd"]:
        return None
    if row["document_date"] in ("", UNKNOWN):
        return None
    declaration = _day(row["document_date"])
    if not date(2020, 9, 1) <= declaration < date(2020, 10, 1):
        return None
    if row["known_at"] != UNKNOWN:
        timestamp = datetime.fromisoformat(row["known_at"])
        if timestamp.utcoffset() is None or timestamp.date() != declaration:
            raise ValueError("INVALID_T_WIRE_PUBLICATION_TIME")
    if any(field not in row for field in TERMS):
        raise ValueError("MISSING_T_RELEASE_FIELD")
    if any(not isinstance(row[field], str) for field in TERMS):
        raise ValueError("INVALID_T_RELEASE_FIELD_TYPE")

    rate = _value("rate_usd", row["rate_usd"])
    due = _value("due_date", row["due_date"])
    record = _value("record_date", row["record_date"])
    if rate is None or due is None or record is None:
        return None
    # Это связь по модельной дате права, а не установление биржевой даты ex
    if not (
        date.fromisoformat(ORIGIN) <= record <= due
        and date(2020, 11, 1) <= due < date(2020, 12, 1)
    ):
        return None
    return row, (rate, due, record)


def accepted_releases(evidence):
    if evidence is None:
        return []
    if not isinstance(evidence, list):
        raise ValueError("T_EVIDENCE_MUST_BE_A_LIST")
    accepted, ids = [], set()
    for row in evidence:
        choice = _release(row)
        if choice is None:
            continue
        document, values = choice
        if document["evidence_id"] in ids:
            raise ValueError(f"DUPLICATE_T_EVIDENCE: {document['evidence_id']}")
        ids.add(document["evidence_id"])
        accepted.append((document, values))
    if len({values for _, values in accepted}) > 1:
        raise ValueError("CONFLICTING_T_ISSUER_DECLARATIONS")
    return sorted((document for document, _ in accepted), key=lambda row: row["evidence_id"])


def terms(previous, evidence):
    """Возвращает строки R120 с ретроспективным дополнением только трех условий T"""
    patches = _checked_previous(previous)
    releases = accepted_releases(evidence)
    if not releases:
        return list(patches.values())

    proof = releases[0]
    for field, unit in TERMS.items():
        key = T, field
        old_patch = patches.get(key)
        if old_patch is None or old_patch["unit"] != unit:
            raise ValueError(f"MISSING_OR_INVALID_T_PATCH_SLOT: {field}")
        proposed = _value(field, proof[field])
        for column in ("old", "new"):
            earlier = _value(field, old_patch[column])
            if earlier is not None and earlier != proposed:
                raise ValueError(f"T_RELEASE_CONFLICTS_WITH_PREVIOUS_VALUE: {field}")
        old_patch.update(new=proof[field], status="DOCUMENTED", evidence_id=proof["evidence_id"],
                         known_at=proof["known_at"], scope="RETROSPECTIVE")
    return list(patches.values())
