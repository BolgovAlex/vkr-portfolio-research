"""Агрегирование прав без записи локальной детализации"""

from collections import Counter

from r133.results.sol_3.api import PUBLIC_FIELDS, UNKNOWN, claims


CASES = (
    ("2017-08-31", "M", "ВСЕ ВХОДНЫЕ ЦЕНЫ"),
    ("2010-07-30", "H", "ПРОПУСК ЦЕНЫ"),
    ("2012-12-31", "H", "НЕИЗВЕСТНЫЕ ПРАВА"),
)
POSITIONS = ("day", "book", "positive", "missing")
PHASE = ("records", "amount_known", "zero_amount", "amount_unknown", "term_known",
         "term_unknown", "term_after_window", "amount_unknown_term_known", "elapsed", "pending")
FLAGS = (
    "price_complete", "all_targets_positive", "slices_with_records", "slices_with_close_records",
    "slices_with_shared_records", "slices_pending_to_close", "slices_pending_at_shared",
    "slices_unknown_amount", "slices_unknown_term", "slices_unknown_amount_or_term",
    "slices_with_unresolved_path", "slices_incomplete_visible", "price_complete_incomplete_visible",
    "price_complete_uncertain_calendar", "shared_observed", "shared_censored",
    "without_records_visible", "without_records_and_gaps", "without_records_without_detected_gaps",
)
FIELDS = (
    *POSITIONS, "end", "prior", "status", "reason", "control", "targets", "entry_session",
    "shared_session", *(k for k in PUBLIC_FIELDS if k not in POSITIONS),
    *(f"{prefix}_{name}" for prefix in ("close", "shared") for name in PHASE), *FLAGS,
)


def _phase(records):
    if records is None:
        return dict.fromkeys(PHASE, UNKNOWN)
    return dict(
        records=len(records),
        amount_known=sum(r["amount_usd"] is not None for r in records),
        zero_amount=sum(r["amount_usd"] == "0" for r in records),
        amount_unknown=sum(r["amount_usd"] is None for r in records),
        term_known=sum(r["first_planned_session"] is not None for r in records),
        term_unknown=sum(r["plan_status"] == UNKNOWN for r in records),
        term_after_window=sum(r["term_reason"] == "TERM_OUTSIDE_WINDOW" for r in records),
        amount_unknown_term_known=sum(r["amount_usd"] is None and r["first_planned_session"] is not None
                                      for r in records),
        elapsed=sum(r["plan_status"] == "ELAPSED" for r in records),
        pending=sum(r["plan_status"] == "PENDING" for r in records),
    )


def _check_control(prior, head, public):
    if prior is None:
        raise ValueError("R131_CONTROL_MISSING")
    for k in ("day", "book", "end", "prior", "targets", *PUBLIC_FIELDS):
        x = public[k] if k in public else head[k]
        if prior[k] != (UNKNOWN if x is None else str(x)):
            raise ValueError(f"R131_CONTROL_{k.upper()}_MISMATCH")


def make_row(job, book, order, signal, size, frame, following, control):
    targets = sum(x > 0 for x in order["x"])
    head = dict(day=job["day"], book=book, end=job["end"], prior=order["prior"], targets=targets,
                entry_session=frame["span"][1])
    result = claims(job, signal, size, frame, following)
    public, private = result["public"], result["private"]
    _check_control(control, head, public)
    close, edge = private["rights_to_close"], private["shared_rights"]
    c, e = _phase(close), _phase(edge)
    if (c["elapsed"], c["pending"], c["term_unknown"]) != tuple(public[k] for k in ("elapsed", "pending", "unknown")):
        raise ValueError("CLOSE_PHASE_COUNTS_MISMATCH")
    if (None if edge is None else e["records"]) != public["shared"]:
        raise ValueError("SHARED_PHASE_COUNTS_MISMATCH")
    rows = close + (edge or [])
    amount_unknown = any(r["amount_usd"] is None for r in rows)
    term_unknown = any(r["plan_status"] == UNKNOWN for r in rows)
    incomplete = bool(public["unresolved"] or amount_unknown or term_unknown)
    priced = targets > 0 and public["missing"] == 0
    with_gaps = bool(incomplete or public["missing"] or edge is None)
    flags = dict(
        price_complete=priced, all_targets_positive=targets > 0 and targets == public["positive"],
        slices_with_records=bool(rows), slices_with_close_records=bool(close),
        slices_with_shared_records=bool(edge), slices_pending_to_close=bool(public["pending"]),
        slices_pending_at_shared=(
            UNKNOWN if edge is None else any(r["plan_status_at_shared_close"] == "PENDING" for r in rows)
        ),
        slices_unknown_amount=amount_unknown, slices_unknown_term=term_unknown,
        slices_unknown_amount_or_term=amount_unknown or term_unknown,
        slices_with_unresolved_path=bool(public["unresolved"]),
        slices_incomplete_visible=incomplete, price_complete_incomplete_visible=priced and incomplete,
        price_complete_uncertain_calendar=priced and (incomplete or edge is None),
        shared_observed=edge is not None, shared_censored=edge is None,
        without_records_visible=not rows, without_records_and_gaps=not rows and with_gaps,
        without_records_without_detected_gaps=not rows and not with_gaps,
    )
    return dict(
        **head, status="OK", reason="", control="MATCH", shared_session=private["shared_session"] or UNKNOWN,
        **{key: UNKNOWN if val is None else val for key, val in public.items()},
        **{f"close_{name}": value for name, value in c.items()},
        **{f"shared_{name}": value for name, value in e.items()},
        **{k: int(v) if type(v) is bool else v for k, v in flags.items()},
    )


def stopped(day, end, book, reason):
    return dict.fromkeys(FIELDS, UNKNOWN) | dict(day=day, end=end, book=book, status="STOP", reason=reason)


def _stats(rows):
    metrics = {k: sum(row[k] for row in rows if isinstance(row[k], int))
               for k in (*PUBLIC_FIELDS, *FLAGS, "targets",
                         *(f"{prefix}_{phase}" for prefix in ("close", "shared") for phase in PHASE))}
    return dict(slices=len(rows), statuses=dict(Counter(r["status"] for r in rows)), **metrics)


def summarize(rows, books):
    by_key = {(r["day"], r["book"]): r for r in rows}
    fields = (*POSITIONS, "end", "entry_session", "shared_session", "prior", "status", "targets",
              "elapsed", "pending", "unknown", "close_amount_unknown", "close_term_unknown",
              "shared", "shared_amount_unknown", "shared_term_unknown", "unresolved", "price_complete")
    examples = [
        {"case": label, **{k: by_key[day, book][k] for k in fields}}
        for day, book, label in CASES
    ]
    return dict(
        total=_stats(rows),
        books={book: _stats([r for r in rows if r["book"] == book]) for book in books},
        strict_and_flat={prior: _stats([r for r in rows if r["prior"] == prior])
                         for prior in ("STRICT", "FLAT")},
        examples=examples, execution="STOP", receipt=UNKNOWN, spendable=UNKNOWN,
        last_observed_shared=max((r["shared_session"] for r in rows if r["shared_session"] != UNKNOWN),
                                 default=None),
    )
