"""Датированная проекция S04 до 31.12.2020 из закрепленных слоев."""
from inputs_a27 import END, ORIGIN, market_primitives, need


def validate_scope(keys):
    need(all(ORIGIN < day <= END for day in keys), "Дата вне дневного окна A27")


def events_at_dates(raw, held_scope):
    validate_scope(held_scope)
    m = market_primitives(raw)
    original = m._indexed(m._parquet(raw["events"], held_scope, m.EVENT_FIELDS, "date", past_anchor=True),
                          ("date", "security_id", "signal_date"))
    corrections = m._indexed(
        m._parquet(raw["corrections"], held_scope, m.EVENT_FIELDS, "date", past_anchor=True),
        ("date", "security_id", "signal_date"),
    )
    carried = m._csv(raw["continuation_events"], held_scope)
    possible = {(day, sid) for day, sid, _ in original.keys() | corrections.keys()} | carried.keys()
    keys = m._key_sets(possible)
    anchors = m._latest(m._parquet(raw["daily_marks"], keys, ("date", "security_id", "signal_date"),
                                  "date", past_anchor=True))
    continuation = m._csv(raw["continuation_marks"], keys)
    check_paths(anchors, continuation)
    return m._dated_events(raw, held_scope, anchors, continuation, original, corrections, carried)


def check_paths(daily, continuation):
    need(not daily.keys() & continuation.keys(), "Продолжение S04 пересекается с дневным рядом")
    need(all(row["signal_date"] and row["signal_date"] < day for (day, sid), row in continuation.items()),
         "У продолжения S04 нет прошлого якоря")


def quotes_at_dates(raw, keys):
    validate_scope(keys)
    m = market_primitives(raw)
    daily = m._latest(m._parquet(raw["daily_marks"], keys, m.MARK_FIELDS, "date", past_anchor=True))
    continuation = m._csv(raw["continuation_marks"], keys)
    check_paths(daily, continuation)
    gaps = m._csv(raw["gaps"], keys)
    xel = m._csv(raw["xel_marks"], keys)
    anchors = m._signal_rows(raw, m._key_sets(
        (daily[key]["signal_date"], key[1]) for key in xel if key in daily
    ))
    quotes = {}
    for day, sids in sorted(keys.items()):
        for sid in sorted(sids):
            key = day, sid
            if key in continuation:
                row, source = continuation[key], "continuation_marks"
            else:
                row, source = daily.get(key), "daily_marks"
            anchor = anchors.get((row["signal_date"], sid)) if row is not None and key in xel else None
            quotes[key] = m._daily_mark(row, source, gaps.get(key), xel.get(key), anchor)
    return quotes
