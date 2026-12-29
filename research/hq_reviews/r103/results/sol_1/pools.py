"""Совместный H60 из текущего P и прежних завершенных месяцев"""

from dataclasses import dataclass

from archive import Archive, month_index


WIDTH = 16
DEPTH = 60
CUT_1996 = month_index("1996-01")


@dataclass(frozen=True, slots=True)
class Pool:
    rows: int | None
    p: int | None
    keys: frozenset[tuple[str, str]] | None
    one_source: frozenset[tuple[str, str]] | None
    history_status: str
    history_reason: str | None
    first_missing: int | None

    @property
    def size(self):
        return len(self.keys) if self.keys is not None else None


def snapshot(archive, month):
    calendar = archive.dates.get(month)
    rows = archive.features.get(month)
    if calendar is None or calendar.intervals is None:
        return None
    if rows is None:
        return {} if calendar.intervals == 0 else None
    return rows if len(rows) == calendar.intervals else None


def ready_history(archive, month):
    history = []
    for past in range(month-61, month-1):
        previous = snapshot(archive, past)
        if previous is None:
            return None, past, "NO_DATED_HISTORY"
        outcomes = archive.after.get(past)
        if outcomes is None and previous:
            return None, past, "NO_HISTORY_ENDS"
        history.append((previous, outcomes or {}))
    return history, None, None


def earlier_observation(feature, past_end, spell, cutoff):
    if past_end is None or past_end.month_end is None or past_end.month_end >= cutoff:
        return False
    return (
        feature is not None and feature.spell == spell and feature.p is True
        and past_end.adj_end is True and past_end.member_end is True
    )


def pool_at(archive: Archive, month: int) -> Pool:
    current = snapshot(archive, month)
    if current is None:
        return Pool(None, None, None, None, "UNKNOWN", "NO_CURRENT_SNAPSHOT", month)
    p = sum(f.p is True for f in current.values())
    if any(f.p is None for f in current.values()):
        return Pool(len(current), None, None, None, "UNKNOWN", "CURRENT_P_UNKNOWN", month)
    history, first_missing, reason = ready_history(archive, month)
    if history is None:
        return Pool(len(current), p, None, None, "UNKNOWN", reason, first_missing)

    cutoff = archive.dates[month].signal
    base = set()
    one_source = set()
    for series, feature in current.items():
        if feature.p is not True or not feature.spell:
            continue
        same_source = feature.sources253 == 1
        for previous, outcomes in reversed(history):
            old = previous.get(series)
            endpoint = outcomes.get(series)
            if not earlier_observation(old, endpoint, feature.spell, cutoff):
                break
            same_source = same_source and old.sources253 == 1 and endpoint.same_source_end is True
        else:
            key = (series, feature.spell)
            base.add(key)
            if same_source:
                one_source.add(key)
    return Pool(len(current), p, frozenset(base), frozenset(one_source), "OK", None, None)


def cut1996(pool, month):
    return pool.keys if month-61 >= CUT_1996 else None


def full_mask(archive, month):
    return all(
        archive.dates.get(m) is not None and archive.dates[m].mask1990 is True
        for m in range(month-61, month+1)
    )
