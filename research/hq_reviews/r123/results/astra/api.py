"""Проверка условий дивиденда R123 без чтения счета, документов или сети"""

from datetime import date
from fractions import Fraction
from re import fullmatch
from urllib.parse import urlsplit

UNKNOWN = "UNKNOWN"
WINDOWS = {"2019": ("2018-01-01", "2020-12-31"), "2021": ("2021-01-01", "2021-12-31")}
CONTROLS = {("137", "2019-02-13"), ("3", "2021-04-08")}
ROLES = {"sol_1", "sol_3", "sol_4"}


def _known(value):
    return isinstance(value, str) and value.strip().upper() not in ("", UNKNOWN)


def _date(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def rate(value, source):
    """Точные USD на акцию, пропуск не становится нулем"""
    if value == UNKNOWN:
        return None
    if isinstance(value, str) and fullmatch(r"[0-9]+(?:\.[0-9]+|/[0-9]+)?", value):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError):
            pass
    raise ValueError(f"{source}.rate: {value!r}")


def _index(rows, source, fields):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{source}: row")
        key = tuple(row.get(field) for field in fields)
        if not all(_known(k) for k in key) or ("date" in fields and not _date(row["date"])):
            raise ValueError(f"{source}: key {key}")
        if key in result:
            raise ValueError(f"{source}: duplicate {key}")
        result[key] = row
    return result


def _direct(url):
    if not _known(url) or any(c.isspace() for c in url):
        return False
    try:
        link = urlsplit(url)
        host = (link.hostname or "").rstrip(".")
        if link.scheme not in ("https", "http") or link.username is not None or not host:
            return False
        if "." not in host or host.endswith((".invalid", ".example", ".test", ".localhost")):
            return False
        if ".".join(host.split(".")[-2:]) in {"example.com", "example.net", "example.org"}:
            return False
        return bool(link.path.strip("/")) and link.path.rstrip("/").lower() != "/search"
    except ValueError:
        return False


def _evidence(case, finding, documents):
    role = case["assignment"]
    refs = finding.get("refs")
    if not _known(refs):
        return "NO_REFS"
    ids = refs.split("|")
    if len(set(ids)) != len(ids) or len(ids) > 8:
        return "REF_LIST"
    start, end = WINDOWS[case["date"][:4]]
    for ref in ids:
        if not fullmatch(r"[^\s|]+", ref) or not ref.startswith(role + "-") or ref == role + "-":
            return "REF_ROLE"
        source = documents.get((ref,))
        if source is None:
            return "UNLISTED_REF"
        issued = source.get("document_date")
        if not _date(issued) or not start <= issued <= end:
            return "DOCUMENT_WINDOW"
        if not _known(source.get("locator")) or not _known(source.get("fact")):
            return "DOCUMENT_FIELDS"
        digest = source.get("sha256")
        if digest != UNKNOWN and not (isinstance(digest, str) and fullmatch("[0-9a-fA-F]{64}", digest)):
            return "DOCUMENT_HASH"
        if role == "control":
            # Локальная метка только двух учебных копий, запрещена в рабочей очереди
            if source.get("url") != f'urn:r123:control:{case["issue"]}:{case["date"]}':
                return "CONTROL_ONLY"
        elif not _direct(source.get("url")):
            return "DOCUMENT_URL"
        elif any("CONTROL_ONLY" in source[k].upper() for k in ("locator", "fact")):
            return "CONTROL_ONLY"
    return None


def _event(case, finding, queue):
    day = case["date"]
    ex, record, due = (finding.get(name, UNKNOWN) for name in ("ex", "record", "due"))
    hint = case.get("pay_hint")
    kind = finding.get("match")
    if kind == "EX":
        if ex != day:
            return "EX_CONFLICT"
    elif kind == "PAY":
        if ex != UNKNOWN:
            return "PAY_WITH_EX"
        if not _date(hint) or hint != due:
            return "PAY_NO_EXACT_DAY"
        compatible = [r for r in queue if r.get("pay_hint") == due
                      and (r["issue"] == case["issue"] or r.get("anchor") == case["anchor"])]
        if len(compatible) != 1:
            return "PAY_AMBIGUOUS"
    else:
        return "NO_LINK"

    if record != UNKNOWN and (not _date(record) or not day <= record <= "2021-12-31"):
        return "RECORD_CONFLICT"
    if due != UNKNOWN:
        if not _date(due) or not day <= due <= "2021-12-31" or (record != UNKNOWN and due < record):
            return "DUE_CONFLICT"
        if _date(hint) and hint != due:
            return "HINT_CONFLICT"
        if case["due"] != UNKNOWN and case["due"] != due:
            return "EXISTING_DAY_CONFLICT"
        if not _date(hint) and any(other["issue"] == case["issue"] and other["date"] != day
                                   and other.get("pay_hint") == due for other in queue):
            return "NEIGHBOR_DAY"
    return None


def _blocked(case, finding, documents, queue):
    role = case.get("assignment")
    key = case["issue"], case["date"]
    if case["date"][:4] not in WINDOWS:
        return "OUT_OF_SCOPE"
    if key in CONTROLS:
        if role != "control":
            return "CONTROL_ONLY"
    elif role not in ROLES:
        return "ASSIGNMENT"
    if not _known(case.get("anchor")) or finding.get("anchor") != case["anchor"]:
        return "ANCHOR"
    issuer = finding.get("issuer")
    if not _known(issuer) or issuer.strip() == case.get("symbol"):
        return "ISSUER"
    if role != "control" and issuer.upper().startswith(("CONTROL_ONLY", "NEGATIVE_CONTROL_ONLY")):
        return "CONTROL_ONLY"
    if finding.get("security_class") != "COMMON":
        return "CLASS"
    if finding.get("unit") != "USD_PER_COMMON_THEN":
        return "UNIT"
    if finding.get("scope") != "RETROSPECTIVE":
        return "SCOPE"
    return _event(case, finding, queue) or _evidence(case, finding, documents)


def resolve(cases, findings, sources):
    """По одному результату на ключ входной очереди, в том же порядке"""
    queue = _index(cases, "cases", ("issue", "date"))
    proposals = _index(findings, "findings", ("issue", "date"))
    documents = _index(sources, "sources", ("ref",))
    for proposal in proposals.values():
        rate(proposal.get("rate", UNKNOWN), "findings")
    results = []
    for (issue, day), case in queue.items():
        old_rate = rate(case.get("rate"), "cases")
        old_day = case.get("due")
        if old_day != UNKNOWN and not _date(old_day):
            raise ValueError(f"cases.due: {old_day!r}")
        result = dict(issue=issue, date=day, rate=case["rate"], due=old_day,
                      match=UNKNOWN, refs=UNKNOWN, reason="NO_FINDING")
        results.append(result)
        proposal = proposals.get((issue, day))
        if proposal is None:
            continue
        failure = _blocked(case, proposal, documents, queue.values())
        if failure:
            result["reason"] = failure
            continue

        proof = proposal["match"]
        reasons = ["DIRECT_EX" if proof == "EX" else "CONDITIONAL_PAY"]
        if case["assignment"] == "control":
            reasons.insert(0, "CONTROL_ONLY")
        for field in ("rate", "due"):
            proposed = proposal.get(field, UNKNOWN)
            if result[field] == UNKNOWN and proposed != UNKNOWN:
                result[field] = proposed
                action = "FILLED"
            elif result[field] == UNKNOWN:
                action = "UNKNOWN"
            elif field == "rate" and proposed != UNKNOWN and old_rate != rate(proposed, "findings"):
                action = "CONFLICT_KEPT"
            else:
                action = "KEPT"
            reasons.append(f"{field.upper()}_{action}")
        result.update(match=proof, refs=proposal["refs"], reason="|".join(reasons))
    return results
