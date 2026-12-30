"""Индекс целых версий сообщений по постоянному ключу и дате публикации."""

from bisect import bisect_right
from typing import NoReturn


FIRST, LAST = 0, 599
KEYS = tuple(f"X{i:02d}" for i in range(24))
KINDS = ("Q", "E")
FIELDS = ("kind", "key", "month", "published", "rev", "ticker", "eligible", "price",
          "mode", "num", "den", "cash", "complete")
QUOTE_FIELDS = ("ticker", "eligible", "price")
EVENT_FIELDS = ("mode", "num", "den", "cash", "complete")
NUMBER_FIELDS = ("eligible", "price", "num", "den", "cash", "complete")


def _fail(location) -> NoReturn:
    raise ValueError(f"STOP {location}")


def _integer(value, location, lower=None, upper=None):
    if type(value) is not int or (lower is not None and value < lower) or (upper is not None and value > upper):
        _fail(location)
    return value


def _key(key):
    if key not in KEYS:
        _fail("key")


def _period(value, name, first=FIRST):
    return _integer(value, name, first, LAST)


def _record(row):
    if not isinstance(row, dict) or row.keys() != set(FIELDS):
        _fail("row/fields")
    kind, key = row["kind"], row["key"]
    if kind not in KINDS:
        _fail("row/kind")
    _key(key)
    month = _period(row["month"], "row/month")
    label = f"{kind}/{key}/{month}"
    revision = _integer(row["rev"], f"{label}/rev", 1)
    _integer(row["published"], f"{label}/{revision}/published", month)
    forbidden = EVENT_FIELDS if kind == "Q" else QUOTE_FIELDS
    for field in forbidden:
        if row[field] is not None:
            _fail(f"{label}/{revision}/{field}")
    for field in NUMBER_FIELDS:
        if row[field] is not None:
            _integer(row[field], f"{label}/{revision}/{field}")
    for field in ("eligible", "complete"):
        if row[field] not in (0, 1, None):
            _fail(f"{label}/{revision}/{field}")
    ticker, mode = row["ticker"], row["mode"]
    if ticker is not None and (not isinstance(ticker, str) or not ticker):
        _fail(f"{label}/{revision}/ticker")
    if mode not in ("LIVE", "EXIT", None):
        _fail(f"{label}/{revision}/mode")
    return kind, key, month


def build(rows):
    """Проверить структуру и индексировать версии независимо от порядка строк."""
    try:
        iterator = iter(rows)
    except TypeError as error:
        raise ValueError("STOP rows") from error
    grouped = {}
    for row in iterator:
        identity = _record(row)
        versions = grouped.setdefault(identity, {})
        rev = row["rev"]
        if rev in versions:
            _fail(f"{'/'.join(map(str, identity))}/{rev}/duplicate")
        versions[rev] = dict(row)
    result = {}
    for identity, versions in grouped.items():
        ordered = tuple(versions[rev] for rev in sorted(versions))
        publications = []
        previous = -1
        label = "/".join(map(str, identity))
        for rev, row in enumerate(ordered, 1):
            if row["rev"] != rev:
                _fail(f"{label}/{rev}/missing_rev")
            published = row["published"]
            if published <= previous:
                _fail(f"{label}/{rev}/publication_order")
            publications.append(published)
            previous = published
        result[identity] = (tuple(publications), ordered)
    return result


def _visible(book, kind, key, month, asof):
    if kind not in KINDS:
        _fail("kind")
    _key(key)
    _period(month, "month")
    _period(asof, "asof")
    if not isinstance(book, dict):
        _fail("book")
    if month > asof:
        return (), 0
    publications, rows = book.get((kind, key, month), ((), ()))
    return rows, bisect_right(publications, asof)


def pick(book, kind, key, month, asof):
    """Вернуть полную последнюю известную версию или None."""
    rows, stop = _visible(book, kind, key, month, asof)
    return dict(rows[stop - 1]) if stop else None


def pair(book, key, end, asof):
    """Вернуть две отметки и событие завершенного интервала на дату сборки."""
    _key(key)
    _period(end, "end", first=1)
    _period(asof, "asof")
    if asof < end:
        return None, None, None
    return pick(book, "Q", key, end - 1, asof), pick(book, "Q", key, end, asof), pick(book, "E", key, end, asof)


def published_versions(book, kind, key, month, asof):
    """Вернуть только видимые версии записи, от первой до выбранной."""
    rows, stop = _visible(book, kind, key, month, asof)
    return tuple(dict(row) for row in rows[:stop])
