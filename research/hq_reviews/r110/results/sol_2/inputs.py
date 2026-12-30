"""Чтение двух закрепленных таблиц TEST."""

import csv
import gzip
import re


TAPE_FIELDS = ("kind", "key", "month", "published", "rev", "ticker", "eligible", "price",
               "mode", "num", "den", "cash", "complete")
REFERENCE_FIELDS = ("key", "end", "asof", "left", "right", "event")
TEXT_FIELDS = ("kind", "key", "ticker", "mode")


def _integer(raw, field, label):
    value = raw.get(field)
    if value in ("", None):
        return None
    if not re.fullmatch(r"-?[0-9]+", value):
        raise ValueError(f"STOP {label}/{field}")
    return int(value)


def _raw(path, fields):
    try:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != fields:
                raise ValueError(f"STOP {path.name}/fields")
            for line, row in enumerate(reader, 2):
                yield line, row
    except FileNotFoundError as error:
        raise ValueError(f"UNKNOWN {path.name}") from error


def tape(path, asof=None):
    """При отсечении разобрать публикацию прежде остальных полей сообщения."""
    result = []
    for line, row in _raw(path, TAPE_FIELDS):
        label = f"tape/{line}"
        published = _integer(row, "published", label)
        if asof is not None and published is not None and published > asof:
            continue
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"STOP {label}/fields")
        result.append({
            field: ((row.get(field) or None) if field in TEXT_FIELDS else
                    published if field == "published" else _integer(row, field, label))
            for field in TAPE_FIELDS
        })
    return result


def reference(path):
    result = []
    for line, row in _raw(path, REFERENCE_FIELDS):
        label = f"versions/{line}"
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"STOP {label}/fields")
        result.append({field: (row.get(field) or None) if field == "key" else _integer(row, field, label)
                       for field in REFERENCE_FIELDS})
    return result
