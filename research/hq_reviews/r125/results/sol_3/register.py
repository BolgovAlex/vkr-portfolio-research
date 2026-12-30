"""Уникальные этапы из опубликованных условий R124, без денежных проводок"""

from api import UNKNOWN


CLAIMS = ("cash_claim", "whole_claim", "fraction_claim", "special_claim")
AVAILABLE = ("free_cash_delta", "successor_available_delta")


def public_event(event):
    """Проекция только полей открытого ретроспективного справочника"""
    values = {field: event.get(field) for field in (*CLAIMS, *AVAILABLE)}
    known = sum(values[field] not in (None, UNKNOWN) for field in CLAIMS)
    if known == 0:
        terms = UNKNOWN
    else:
        terms = "KNOWN" if known == len(CLAIMS) else "PARTIAL"
    return dict(
        ticker=event["ticker"], event_day=event["day"], kind=event["kind"],
        state=event["state"], successor=event["successor"] or None, terms_status=terms, **values,
    )


def advance(registry, start, end, events):
    """Повтор на общем краю видим в паре и хранится один раз в регистре"""
    updated = {key: dict(phases) for key, phases in registry.items()}
    observations = []
    for event in sorted(events, key=lambda row: (row["day"], row["ticker"])):
        phases = updated.setdefault(event["event_id"], {})
        day = event["day"]
        label = f"register {event['ticker']}/{day}"
        if phases:
            latest = phases[max(phases)]["event"]
            if (latest["ticker"], latest["kind"]) != (event["ticker"], event["kind"]):
                raise ValueError(f"{label}: EVENT_ID_CONFLICT")
        if day in phases:
            previous = phases[day]
            if previous["event"] != event:
                raise ValueError(f"{label}: SHARED_EDGE_CONFLICT")
            if previous["end"] != start or day != start:
                raise ValueError(f"{label}: REPEAT_AWAY_FROM_SHARED_EDGE")
            observation = "SHARED_EDGE_REPEAT"
        else:
            if phases and day < max(phases):
                raise ValueError(f"{label}: PHASE_OUT_OF_ORDER")
            observation = "NEW_EVENT" if not phases else "NEW_STATE"
            phases[day] = dict(start=start, end=end, event=dict(event))
        observations.append(dict(start=start, end=end, observation=observation, **public_event(event)))
    return updated, observations


def final_rows(registry):
    rows = []
    for phases in registry.values():
        first, last = phases[min(phases)], phases[max(phases)]
        rows.append(dict(
            first_visible_end=first["end"], latest_visible_end=last["end"],
            distinct_phases=len(phases), **public_event(last["event"]),
        ))
    return sorted(rows, key=lambda row: (row["ticker"], row["event_day"]))
