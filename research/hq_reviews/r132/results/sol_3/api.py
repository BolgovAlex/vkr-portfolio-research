"""Контроль денежного месяца и изменение календаря прав при смене целого количества"""

from fractions import Fraction


UNKNOWN = "UNKNOWN"
SWITCH = "2021-10-29"
LINKS = ("stayed", "left", "unknown_link")
RIGHT_STATUS = (
    "elapsed", "pending", "unknown", "shared", "unresolved", "pending_1", "unknown_1",
    "pending_5", "unknown_5",
)
CHANGES = (
    "positive_to_zero", "retained_positive", "reduced_positive", "lost_accrued", "lost_pending",
    "lost_unknown", "lost_shared", "lost_unresolved", "retained_record_disagreement",
    "retained_status_changed", "retained_amount_knowledge_changed", "retained_known_amount_changed",
    "retained_pending_amount_changed", "retained_count_disagreement",
)


def cash_weights(signal):
    """Замораживает исходный состав и равные доли до получения ответа"""
    members = signal["members"]
    n = len(members)
    each = min(Fraction(4, 5 * n), Fraction(1, 10)) if n else Fraction()
    return dict.fromkeys(members, each)


def _return(row, series):
    value = row.get("values", {}).get(series)
    if value is None:
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        out = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ValueError("INVALID_MONTHLY_RETURN") from None
    if out < -1:
        raise ValueError("RETURN_BELOW_MINUS_ONE")
    return out


def cash_month(weights, outcome, end):
    """Сравнивает равные доли с нулевой доходностью денег на одном месяце"""
    if outcome is not None and (outcome["day"] != end or not isinstance(outcome["rows"], dict)):
        raise ValueError("CASH_OUTCOME_DATE_OR_FORMAT")
    records = outcome["rows"] if outcome is not None else {}
    series = "snapshot" if end <= SWITCH else "s02"
    bucket = {link: dict(known=0, unknown=0, unknown_weight=Fraction()) for link in LINKS}
    assigned = sum(weights.values(), Fraction())
    observed = Fraction()
    n = known = 0
    for key, w in weights.items():
        if not w:
            continue
        n += 1
        row = records.get(key, {})
        leaving = row.get("leaving")
        kind = "left" if leaving is True else "stayed" if leaving is False else "unknown_link"
        result = _return(row, series)
        if result is None:
            bucket[kind]["unknown"] += 1
            bucket[kind]["unknown_weight"] += w
        else:
            bucket[kind]["known"] += 1
            observed += w * result
            known += 1
    missing = sum((v["unknown_weight"] for v in bucket.values()), Fraction())
    return dict(
        status="FULL" if n and known == n else "PARTIAL" if known else
        "NO_OUTCOME" if n else "EMPTY_SELECTION",
        series=series, assigned=assigned, n=n, known=known, unknown_weight=missing, bucket=bucket,
        exact=observed if n and n == known else None,
        flat=observed if known else None,
        exit_loss=observed - bucket["left"]["unknown_weight"] if known else None,
    )


def removed_quantities(base, current):
    if base.keys() != current.keys():
        raise ValueError("SIZE_CHANGED_QUANTITY_KEYS")
    if any((old is None) != (current[key] is None)
           or old is not None and current[key] > old for key, old in base.items()):
        raise ValueError("SIZE_NOT_MONOTONE")
    return {key: old if old is not None and old > 0 and current[key] == 0 else 0
            for key, old in base.items()}


def rights_change(base_qty, qty, base, current, removed=None):
    """Отделяет выпавшие права от изменений по оставшимся положительным позициям"""
    removed_qty = removed_quantities(base_qty, qty)
    base_counts, _, base_records, old_day = base
    counts, _, records, day = current
    if old_day != day:
        raise ValueError("RIGHTS_DIFFERENT_DECISION")
    if any(removed_qty.values()) != (removed is not None):
        raise ValueError("RIGHTS_MISSING_REMOVED_SUBSET")
    gone_counts = removed[0] if removed is not None else dict.fromkeys(RIGHT_STATUS, 0)
    gone = {(r.security_id, r.day) for r in removed[2]} if removed is not None else set()
    old = {(r.security_id, r.day): r for r in base_records if (r.security_id, r.day) not in gone}
    new = {(r.security_id, r.day): r for r in records}
    d = dict.fromkeys(CHANGES, 0)
    d.update(
        positive_to_zero=sum(v > 0 for v in removed_qty.values()),
        retained_positive=counts["positive"],
        reduced_positive=sum(0 < v < base_qty[key] for key, v in qty.items() if v is not None),
        lost_accrued=len(gone),
        lost_pending=gone_counts["pending"],
        lost_unknown=gone_counts["unknown"],
        lost_shared=gone_counts["shared"],
        lost_unresolved=gone_counts["unresolved"],
        retained_record_disagreement=len(old.keys() ^ new.keys()),
        retained_count_disagreement=sum(
            base_counts[k] - gone_counts[k] != counts[k] for k in RIGHT_STATUS
        ),
    )
    for key in old.keys() & new.keys():
        a, b = old[key], new[key]
        d["retained_status_changed"] += any(a.status(day, t) != b.status(day, t) for t in (0, 1, 5))
        d["retained_amount_knowledge_changed"] += (a.amount is None) != (b.amount is None)
        if a.amount is not None and b.amount is not None and a.amount != b.amount:
            d["retained_known_amount_changed"] += 1
            d["retained_pending_amount_changed"] += b.status(day, 0) == "pending"
    return d
