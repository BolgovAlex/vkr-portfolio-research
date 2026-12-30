"""Чтение упорядоченных и закрепленных таблиц S04."""

import csv
import gzip
from collections import defaultdict
from itertools import groupby


PATH_HEADER = "signal,issue,date,old,quote,factor,basis_failure,cash_failure"
EVENT_HEADER = "signal,issue,date,entry,kind,status,factor,basis_failure,cash_failure,cash,due,fix,fix_due"
OVERLAY_HEADER = "issue,date,main,cta_first,reason,aux_disagrees"
RULES = (
    "PATH", "CTA_GAP", "CTA_OVERLAP", "CTA_VS_PATH", "PATH_CONFLICT",
    "CTA_CONFLICT", "VALUATION", "AUX_CONFLICT", "NO_MARK",
)
LAST_SESSION = "2021-12-31"


def _read(path, header):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != header.split(","):
            raise ValueError(f"STOP: заголовок {path.name} расходится с контрактом")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"STOP: нарушена форма строки {path.name} {reader.line_num}")
            yield row


def _flags(row, *fields):
    if any(row[field] not in ("0", "1") for field in fields):
        raise ValueError("STOP: неверный флаг исходной строки")


def read_overlay(path):
    from api import positive_price, session_key

    patches = {}
    for row in _read(path, OVERLAY_HEADER):
        key = session_key(row)
        if key[0] > LAST_SESSION or key in patches or row["reason"] not in RULES:
            raise ValueError(f"STOP: повтор или неизвестное правило overlay на {key}")
        _flags(row, "aux_disagrees")
        positive_price(row, "main")
        positive_price(row, "cta_first")
        patches[key] = row
    return patches


def read_events(path):
    from api import day, session_key

    grouped, seen = defaultdict(list), set()
    for row in _read(path, EVENT_HEADER):
        key = session_key(row)
        signal = day(row["signal"])
        event = key, signal, row["kind"]
        if not signal <= key[0] <= LAST_SESSION or event in seen or row["kind"] not in ("dividends", "splits"):
            raise ValueError(f"STOP: неверное или повторное событие {event}")
        _flags(row, "entry", "basis_failure", "cash_failure")
        grouped[key].append(row)
        seen.add(event)
    return dict(grouped)


def _keyed_paths(path):
    from api import day, session_key

    previous = None
    for row in _read(path, PATH_HEADER):
        key = session_key(row)
        if key[0] > LAST_SESSION:
            raise ValueError(f"STOP: сессия за допущенной границей на {key}")
        if previous is not None and key < previous:
            raise ValueError(f"STOP: нарушен порядок paths на {key}")
        if day(row["signal"]) > key[0]:
            raise ValueError(f"STOP: будущий сигнал в paths на {key}")
        _flags(row, "basis_failure", "cash_failure")
        if row["quote"] not in ("OK", "BASIS", "BAR") or (row["quote"] == "OK") != bool(row["old"]):
            raise ValueError(f"STOP: несовместимый статус цены на {key}")
        yield key, row
        previous = key


def path_batches(path):
    for key, group in groupby(_keyed_paths(path), key=lambda item: item[0]):
        rows = [row for _, row in group]
        signals = [r["signal"] for r in rows]
        if len(rows) > 2 or signals != sorted(set(signals)):
            raise ValueError(f"STOP: повтор, нарушенный порядок или лишний путь на {key}")
        yield key, rows
