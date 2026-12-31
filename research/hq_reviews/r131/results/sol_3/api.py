"""Календарь денежных прав на условные целые количества R131"""

from r130.results.sol_3.api import measure


FIELDS = ("missing", "positive", "elapsed", "pending", "unknown", "shared", "unresolved")
DELAYS = (0, 1, 5)


def _validate(job, signal, quantities, frame):
    if not all(isinstance(obj, dict) for obj in (job, signal, quantities, frame)):
        raise ValueError("CLAIMS_INVALID_INPUT")
    if (job.get("day") != signal.get("day") or job.get("day") != frame.get("start")
            or job.get("end") != frame.get("day")):
        raise ValueError("CLAIMS_DATE_MISMATCH")
    keys, members = job.get("keys"), signal.get("members")
    if (not isinstance(keys, (list, tuple)) or not isinstance(members, dict)
            or any(not isinstance(key, str) or not key for key in keys)
            or len(keys) != len(set(keys)) or not set(keys) <= members.keys()):
        raise ValueError("CLAIMS_INVALID_JOB_KEYS")
    if quantities.keys() != members.keys():
        raise ValueError("CLAIMS_QUANTITY_KEYS_MISMATCH")
    selected = set(keys)
    if any(v != 0 for key, v in quantities.items() if key not in selected):
        raise ValueError("CLAIMS_NONZERO_OR_UNKNOWN_OUTSIDE_TARGET")


def evaluate(job, signal, quantities, frame, following, sessions):
    """Счетчики и точные суммы на условные позиции для отчета роли"""
    _validate(job, signal, quantities, frame)
    observed, records, decision = measure(signal, quantities, frame, following, sessions)
    result = {key: observed[key] for key in FIELDS}
    for delay in DELAYS[1:]:
        statuses = [record.status(decision, delay) for record in records]
        result[f"pending_{delay}"] = statuses.count("pending")
        result[f"unknown_{delay}"] = statuses.count("unknown")
    return result, observed, records, decision


def claims(job, signal, quantities, frame, following, sessions):
    """Счетчики к следующему закрытию и отдельно для первой общей сессии"""
    return evaluate(job, signal, quantities, frame, following, sessions)[0]
