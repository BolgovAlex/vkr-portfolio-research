"""Отбор выпусков по одной и той же истории, доступной к сигналу."""

from datetime import datetime, timezone


WINDOW = 60
MASKS = ("price7", "price2")
GROUPS = ("FIRST", "LAST")
SIZE = 16


def history(t):
    if type(t) is not int:
        raise ValueError("STOP t")
    return range(t - WINDOW - 1, t - 1)


def utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("STOP timestamp")
    return value.astimezone(timezone.utc)


def flag(row, mask):
    if not isinstance(row, dict):
        raise ValueError("STOP feature row")
    value = row.get(mask)
    if type(value) is not int or value not in (0, 1):
        raise ValueError(f"STOP feature/{mask}")
    return value


def history_issues(t, key, flags, ready, cutoff, mask):
    """Дать причины по нужным строкам в хронологическом порядке."""
    for s in history(t):
        month = flags[s]
        if key not in month:
            yield s, "HISTORY_KEY_ABSENT"
        elif not flag(month[key], mask):
            yield s, "HISTORY_MASK_MISSING"
        else:
            label = (s, key)
            if label not in ready:
                yield s, "HISTORY_TIMING_ABSENT"
            elif utc(ready[label]) >= cutoff:
                yield s, "HISTORY_TIMING_LATE"


def choose(t, flags, ready, cutoff, mask):
    """Вернуть полный пул в рангах текущего сигнала или None при пропуске месяца."""
    months = history(t)
    if mask not in MASKS or not isinstance(flags, dict) or not isinstance(ready, dict):
        raise ValueError("STOP selection input")
    cutoff = utc(cutoff)
    if t not in flags or any(s not in flags for s in months):
        return None
    if not isinstance(flags[t], dict) or any(not isinstance(flags[s], dict) for s in months):
        raise ValueError("STOP monthly features")
    ranked = {}
    seen = set()
    for key, row in flags[t].items():
        usable = flag(row, mask)
        rank = row.get("rank")
        if not isinstance(key, str) or not key or type(rank) is not int or rank < 0 or rank in seen:
            raise ValueError(f"STOP rank/{t}/{key}")
        seen.add(rank)
        if usable and next(history_issues(t, key, flags, ready, cutoff, mask), None) is None:
            ranked[key] = rank
    return sorted(ranked, key=ranked.__getitem__)


def groups(keys):
    """Сохранить порядок рангов и в первом, и в последнем срезе."""
    if keys is None or len(keys) < SIZE:
        return {}
    return {"FIRST": keys[:SIZE], "LAST": keys[-SIZE:]}
