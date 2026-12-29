"""Условные пулы Марковица с запретом чтения текущих и будущих исходов"""

from dataclasses import dataclass
from itertools import islice

from archive import Archive, Feature, month_index


LENGTHS = (12, 24, 36, 60)
SIZE = 16
CUTOFF_2000 = month_index("2000-01")
PRICE_WARMUP = 253


@dataclass(frozen=True, slots=True)
class History:
    length: int | None
    block_month: int | None
    reason: str | None
    status: str

    def supports(self, horizon):
        return self.length is not None and self.length >= horizon


@dataclass(frozen=True, slots=True)
class Member:
    series: str
    spell: str | None
    p: bool | None
    p_reason: str | None
    base: History
    no_spell: History
    one_source: History
    cut2000: History


@dataclass(frozen=True, slots=True)
class Pool:
    month: int
    status: str
    reason: str | None
    rows: int | None
    members: tuple[Member, ...]

    def keys(self, size, mode="base"):
        if size not in LENGTHS or mode not in {"base", "no_spell", "one_source", "cut2000"}:
            raise ValueError("Неизвестная длина истории или маска")
        if self.status == "UNKNOWN":
            return None
        return frozenset((r.series, r.spell) for r in self.members if getattr(r, mode).supports(size))


def p_status(row: Feature):
    if row.conflict is True:
        return False, "CONFLICT"
    if row.history_adj is not None and row.history_adj != PRICE_WARMUP:
        return False, "SHORT_ADJUSTED_HISTORY" if row.history_adj < PRICE_WARMUP else "INVALID_ADJUSTED_HISTORY"
    if row.history_adj is None or row.conflict is None:
        return None, "P_UNCONFIRMED"
    return True, None


def past_failure(archive, month, series, spell, cutoff, same_spell, one_source):
    old_rows = archive.series.get(month)
    if old_rows is None:
        calendar = archive.dates.get(month)
        if not (calendar and calendar.intervals == 0):
            return "PAST_SNAPSHOT_UNKNOWN", "UNKNOWN"
        return "SERIES_ABSENT", "STOP"
    old = old_rows.get(series)
    if old is None:
        if archive.dates[month].intervals is None or len(old_rows) < archive.dates[month].intervals:
            return "PAST_SERIES_UNCONFIRMED", "UNKNOWN"
        return "SERIES_ABSENT", "STOP"
    p, cause = p_status(old)
    if p is not True:
        return "PAST_" + cause, "UNKNOWN" if p is None else "STOP"
    if same_spell:
        if old.spell is None:
            return "PAST_SPELL_UNKNOWN", "UNKNOWN"
        if old.spell != spell:
            return "DIFFERENT_SPELL", "STOP"
    if one_source and old.sources253 != 1:
        return ("PAST_SOURCE_UNKNOWN", "UNKNOWN") if old.sources253 is None else ("PAST_NOT_ONE_SOURCE", "STOP")

    resolution = archive.after.get(month, {}).get(series)
    if resolution is None or resolution.month_end is None:
        return "PAST_END_UNKNOWN", "UNKNOWN"
    if resolution.month_end >= cutoff:
        return "PAST_END_NOT_BEFORE_SIGNAL", "STOP"

    # Значения на конце используются только после временной отсечки
    if resolution.adj_end is False:
        return "PAST_END_ADJ_UNAVAILABLE", "STOP"
    if resolution.member_end is False:
        return "PAST_MEMBER_END_FALSE", "STOP"
    if resolution.adj_end is None or resolution.member_end is None:
        return "PAST_END_FLAGS_UNKNOWN", "UNKNOWN"
    if one_source and resolution.same_source_end is not True:
        return ("PAST_END_SOURCE_UNKNOWN", "UNKNOWN") if resolution.same_source_end is None else ("PAST_END_SOURCE_CHANGED", "STOP")
    return None, "OK"


def history(archive, month, series, current, cutoff, *, same_spell=True, one_source=False):
    if same_spell and current.spell is None:
        return History(None, month, "CURRENT_SPELL_UNKNOWN", "UNKNOWN")
    if one_source and current.sources253 != 1:
        if current.sources253 is None:
            return History(None, month, "CURRENT_SOURCE_UNKNOWN", "UNKNOWN")
        return History(None, month, "CURRENT_NOT_ONE_SOURCE", "STOP")

    end = month - 2
    for length in range(LENGTHS[-1]):
        past = end - length
        cause, status = past_failure(archive, past, series, current.spell, cutoff, same_spell, one_source)
        if cause:
            return History(length, past, cause, status)
    return History(LENGTHS[-1], None, None, "OK")


def trim_before_2000(result, month):
    if result.length is None:
        return result
    permitted = max(0, month - 1 - CUTOFF_2000)
    if permitted < LENGTHS[-1] and permitted <= result.length:
        return History(permitted, min(month-2, CUTOFF_2000-1), "CUT_BEFORE_2000", "STOP")
    return result


def make_member(archive, month, series, feature, cutoff):
    p, cause = p_status(feature)
    if p is not True:
        absent = History(None, month, cause, "UNKNOWN" if p is None else "STOP")
        return Member(series, feature.spell, p, cause, absent, absent, absent, absent)
    base = history(archive, month, series, feature, cutoff)
    no_spell = history(archive, month, series, feature, cutoff, same_spell=False)
    one_source = history(archive, month, series, feature, cutoff, one_source=True)
    return Member(series, feature.spell, p, None, base, no_spell, one_source, trim_before_2000(base, month))


def pool_at(archive: Archive, month: int) -> Pool:
    calendar = archive.dates.get(month)
    rows = archive.series.get(month)
    if calendar is None:
        return Pool(month, "UNKNOWN", "NO_CALENDAR", None, ())
    if rows is None and calendar.intervals != 0:
        return Pool(month, "UNKNOWN", "NO_DATED_MEMBERSHIP", None, ())
    rows = rows if rows is not None else {}
    members = tuple(
        make_member(archive, month, series, row, calendar.signal) for series, row in sorted(rows.items())
    )
    if any(row.p is None for row in members) or calendar.intervals != len(rows):
        return Pool(month, "PARTIAL", "INCOMPLETE_SIGNAL", len(rows), members)
    return Pool(month, "OK", None, len(rows), members)


def counts_of_places(pools, size=SIZE):
    """Достижимая граница по независимым наборам фиксированной ширины"""
    if not pools or any(pool is None for pool in pools):
        return None, None, None, "UNKNOWN"
    common = set.intersection(*(set(pool) for pool in pools))
    if any(len(pool) < size for pool in pools):
        return len(common), None, None, "NOT_APPLICABLE"
    maximum = min(size, len(common))
    return len(common), maximum, size - maximum, "OK"


def attaining_slots(pools, size=SIZE):
    if counts_of_places(pools, size)[-1] != "OK":
        return None
    common = set.intersection(*(set(pool) for pool in pools))
    fixed = tuple(islice(sorted(common), size))
    locked = frozenset(fixed)
    return tuple(fixed + tuple(islice(sorted(pool - locked), size - len(fixed))) for pool in pools)
