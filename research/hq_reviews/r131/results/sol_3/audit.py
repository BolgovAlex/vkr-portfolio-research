"""Проверка условных прав E и контрфактического удаления выпусков"""

from collections import Counter, defaultdict
from fractions import Fraction

from r130.results.sol_2.api import budget
from r130.results.sol_3.api import measure
from r131.results.sol_3.api import DELAYS, FIELDS, evaluate


FIRST = "2010-07-30"
CAPITAL = 100_000
UNKNOWN = "UNKNOWN"
MIN_SECURITIES = 5
GROUPS = ("linked", "unlinked")
DETAILS = (
    "amount_known", "amount_unknown", "amount_and_plan_known",
    "session_gap_paths", "unit_unknown_paths", "cash_unresolved_paths", "cash_gap_without_record_paths",
    "incompatible_entry_paths", "paths_without_record_to_e", "entry_excluded", "outside_right_edge",
)
BASE = (
    *FIELDS, "pending_1", "unknown_1", "pending_5", "unknown_5", *DETAILS,
    "zero_amount_rights", "known_amount_unknown_term", "unknown_amount_and_term",
)
PUBLIC = (
    *BASE,
    *(f"censored_{delay}" for delay in DELAYS),
    *(f"delay_{d}_{k}" for d in DELAYS[1:] for k in ("records", "positive", "zero", "amount_unknown")),
    *(f"{group}_{k}" for group in GROUPS for k in ("positions", "rights_to_e", "shared_new")),
    *(f"common_{group}_{status}_{d}" for group in GROUPS for d in DELAYS
      for status in ("elapsed", "pending", "unknown")),
    *(f"dropped_prior_pending_{d}" for d in DELAYS),
)
MONEY = (
    *(f"delay_{d}" for d in DELAYS[1:]),
    *(f"pending_e_{d}" for d in DELAYS),
    *(f"dropped_prior_pending_{d}" for d in DELAYS),
)


def weights(job, signal, equal):
    """Фиксирует веса E на исходных метках перед загрузкой своего кадра"""
    if job["day"] != signal["day"] or not set(job["keys"]) <= signal["members"].keys():
        raise ValueError("E_SIGNAL_MISMATCH")
    keys = job["keys"]
    x = equal(len(keys), (0.0,) * len(keys), 0.0)
    target = {key: Fraction(str(float(v))) for key, v in zip(keys, x, strict=True)}
    return {key: target.get(key, Fraction()) for key in signal["members"]}


def _next_links(job, next_job):
    if next_job is None:
        return None
    if next_job["day"] != job["end"]:
        raise ValueError("LINKS_WRONG_NEXT_SIGNAL")
    links = next_job.get("links")
    if not isinstance(links, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in links.items()
    ):
        raise ValueError("LINKS_INVALID_MAP")
    old_keys = set(links.values())
    if (len(old_keys) != len(links) or not old_keys <= set(job["keys"])
            or not links.keys() <= set(next_job["keys"])):
        raise ValueError("LINKS_NONUNIQUE_OR_OUTSIDE_TARGETS")
    return old_keys


def _shared_split(signal, quantities, frame, following, sessions, counts, linked):
    """Применяет те же правила R130 к подмножеству связанных старых позиций"""
    if counts["shared"] == 0:
        return 0
    kept = {key: qty if key in linked else 0 for key, qty in quantities.items()}
    kept_positive = sum(q is not None and q > 0 for q in kept.values())
    if kept_positive == counts["positive"]:
        return counts["shared"]
    if kept_positive == 0:
        return 0
    by_link, _, _ = measure(signal, kept, frame, following, sessions)
    return by_link["shared"]


def _group(sid, linked_sids):
    return "linked" if sid in linked_sids else "unlinked"


def month(job, signal, w, frame, next_job, following, sessions):
    """Считает один контроль E с нуля и отделяет диагностику следующего состава"""
    sized = budget(signal, w, frame, CAPITAL)
    quantities = sized["quantities"]
    counts, raw, records, decision = evaluate(job, signal, quantities, frame, following, sessions)
    linked = _next_links(job, next_job)
    if (linked is None) != (following is None):
        raise ValueError("LINKS_AND_FRAME_BOUNDARY_MISMATCH")
    data = Counter(counts)
    data.update({field: raw[field] for field in DETAILS})
    values = {name: {} for name in MONEY}
    common = decision + 1 if following is not None else None
    linked_sids = set()
    if linked is not None:
        linked_sids = {signal["members"][key]["cusip"] for key in linked
                       if quantities[key] is not None and quantities[key] > 0}
        data["linked_positions"] = sum(quantities[k] is not None and quantities[k] > 0 for k in linked)
        data["unlinked_positions"] = counts["positive"] - data["linked_positions"]
        data["linked_shared_new"] = _shared_split(signal, quantities, frame, following, sessions, counts, linked)
        data["unlinked_shared_new"] = counts["shared"] - data["linked_shared_new"]

    for record in records:
        key = job["day"], record.security_id, record.day
        at_zero = record.status(decision, 0)
        data["zero_amount_rights"] += record.amount == 0
        data["known_amount_unknown_term"] += at_zero == "unknown" and record.amount is not None
        data["unknown_amount_and_term"] += at_zero == "unknown" and record.amount is None
        group = _group(record.security_id, linked_sids) if common is not None else None
        if group is not None:
            data[f"{group}_rights_to_e"] += 1
        for delay in DELAYS:
            e_status = record.status(decision, delay)
            if e_status == "pending" and record.amount is not None:
                values[f"pending_e_{delay}"][key] = record.amount
            if record.after_window or (record.first_index is not None
                                       and record.first_index + delay >= len(sessions.days)):
                data[f"censored_{delay}"] += 1
            if delay and at_zero == "elapsed" and e_status == "pending":
                data[f"delay_{delay}_records"] += 1
                if record.amount is None:
                    data[f"delay_{delay}_amount_unknown"] += 1
                else:
                    suffix = "positive" if record.amount > 0 else "zero"
                    data[f"delay_{delay}_{suffix}"] += 1
                    values[f"delay_{delay}"][key] = record.amount
            if common is not None:
                shared_status = record.status(common, delay)
                data[f"common_{group}_{shared_status}_{delay}"] += 1
                if group == "unlinked" and shared_status == "pending":
                    data[f"dropped_prior_pending_{delay}"] += 1
                    if record.amount is not None:
                        values[f"dropped_prior_pending_{delay}"][key] = record.amount

    if not job["keys"]:
        status = "EMPTY_E"
    elif not counts["positive"]:
        status = "UNKNOWN_QUANTITY" if counts["missing"] else "NO_POSITIVE_QUANTITY"
    elif data["amount_known"]:
        status = "OBSERVED_AMOUNT"
    elif data["amount_unknown"]:
        status = "UNKNOWN_AMOUNT"
    else:
        status = "NO_OBSERVED_CASH_RIGHT"
    properties = {
        "signal": job["day"], "end": job["end"], "status": status, "reason": "",
        "selected": len(job["keys"]),
        "shared_session": following["span"][1] if following is not None else UNKNOWN,
        "next_ready": next_job["ready"] if next_job is not None else UNKNOWN,
    }
    return {
        **properties,
        **{field: UNKNOWN if common is None and _requires_common(field) else data[field]
           for field in PUBLIC},
    }, values


def _requires_common(field):
    return field == "shared" or field.startswith(("linked_", "unlinked_", "common_", "dropped_"))


def stopped(job, stage, reason):
    return {
        "signal": job["day"], "end": job["end"], "status": "STOP", "reason": f"{stage}/{reason}",
        "selected": len(job["keys"]), "shared_session": UNKNOWN, "next_ready": UNKNOWN,
        **{field: UNKNOWN for field in PUBLIC},
    }


def _support(terms):
    combined = defaultdict(Fraction)
    for weight, values in terms:
        for key, value in values.items():
            combined[key] += value * weight
    return {key[1] for key, value in combined.items() if value}


def _publish(columns, denominators):
    """Округляет агрегаты после проверки сумм и разностей по числу выпусков"""
    release = {}
    for name in MONEY:
        n = denominators[name]
        if not n or not columns[name]:
            release[name] = None
            continue
        own = _support(((1, columns[name]),))
        safe = len(own) >= MIN_SECURITIES or not own
        for prior, result in release.items():
            if result is None:
                continue
            diff = _support(((denominators[prior], columns[name]), (-n, columns[prior])))
            safe = safe and (len(diff) >= MIN_SECURITIES or not diff)
        if safe:
            mean = sum(columns[name].values(), Fraction()) / n
            release[name] = round(mean)
        else:
            release[name] = None
    return release


def _percentage(part, total):
    if not total:
        return None
    tenth = round(Fraction(1000 * part, total))
    return f"{tenth // 10}.{tenth % 10}"


def summarize(rows, monetary):
    columns = {name: {} for name in MONEY}
    for monthly in monetary:
        for name in columns:
            columns[name].update(monthly[name])
    n = len(rows)
    comparable = [row for row in rows if row["shared_session"] != UNKNOWN]
    valid = [row for row in rows if row["status"] != "STOP"]
    denominators = {name: n if not name.startswith("dropped_") else len(comparable) for name in MONEY}
    release = _publish(columns, denominators)
    totals = {field: sum(row[field] for row in rows if isinstance(row[field], int))
              for field in (*PUBLIC, "selected")}
    timings = {}
    for delay in DELAYS[1:]:
        prefix = f"delay_{delay}"
        timings[str(delay)] = dict(
            changed_records=totals[f"{prefix}_records"], known_positive=totals[f"{prefix}_positive"],
            known_zero=totals[f"{prefix}_zero"], unknown_amount=totals[f"{prefix}_amount_unknown"],
            dates_with_positive_change=sum(row[f"{prefix}_positive"] > 0 for row in valid),
            mean_known_component_usd=release[prefix], mean_denominator=n,
            upper_bound_all_rights=UNKNOWN,
        )
    drop = {}
    for delay in DELAYS:
        prefix = f"dropped_prior_pending_{delay}"
        dropped = totals[prefix]
        kept = totals[f"common_linked_pending_{delay}"]
        drop[str(delay)] = dict(
            dropped_previous_pending=dropped, linked_previous_pending=kept,
            share_removed_pct=_percentage(dropped, dropped + kept),
            dropped_previous_unknown=totals[f"common_unlinked_unknown_{delay}"],
            linked_previous_unknown=totals[f"common_linked_unknown_{delay}"],
            mean_known_pending_removed_usd=release[prefix], mean_denominator=len(comparable),
        )
    return dict(
        signals=n, months_with_positive=sum(row["positive"] > 0 for row in valid),
        months_without_known_amount=sum(row["amount_known"] == 0 for row in valid),
        statuses=dict(Counter(row["status"] for row in rows)), stopped_slices=n - len(valid),
        boundaries_with_following=len(comparable), totals=totals,
        timing=timings, drop=drop,
        share_shared_new_removed_pct=_percentage(
            totals["unlinked_shared_new"], totals["linked_shared_new"] + totals["unlinked_shared_new"],
        ),
        mean_known_pending_e_usd={str(d): release[f"pending_e_{d}"] for d in DELAYS},
        receipt=UNKNOWN, spendable=UNKNOWN, event_completeness=UNKNOWN, execution="STOP",
    )
