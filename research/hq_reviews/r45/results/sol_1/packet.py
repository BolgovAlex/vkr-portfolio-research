"""Нормализация пакета и зависимости от будущей цены"""

import csv
from hashlib import sha256
from io import StringIO
import re


K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
KEY = ("model", "signal", "security_id")
PACKET_FIELDS = (*K, "security_id", "held", "target", "change", "limit_cents",
                 "reserve_usd", "required_exit", "submission")
PRICE_FIELDS = (
    "model", "signal", "security_id", "limit_check", "valuation_if_refused",
    "valuation_if_filled", "valuation_without_order", "source_status", "price_reads",
)


def expect(ok, message, key=()):
    if not ok:
        detail = " ".join(key)
        raise ValueError(f"{message} {detail}".rstrip())


def csv_rows(raw, fields=None):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    names = tuple(reader.fieldnames or ())
    expect(names and len(set(names)) == len(names) and all(names), "неверный заголовок CSV")
    expect(fields is None or names == tuple(fields), "другая схема CSV")
    records = list(reader)
    expect(all(None not in row and None not in row.values() for row in records), "неполная или лишняя колонка")
    return records


def csv_bytes(records, fields):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode("utf-8")


def index(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        expect(key not in result, "повтор ключа", key)
        result[key] = row
    return result


def decimal_usd(value):
    expect(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value), "резерв должен быть десятичным числом без экспоненты")
    whole, _, digits = value.partition(".")
    digits = digits.rstrip("0")
    return f"{int(whole)}.{digits}" if digits else str(int(whole))


def canonical_rows(records):
    """Детерминированные строки с точным десятичным представлением резерва"""
    normalized = []
    for row in records:
        expect(set(row) == set(PACKET_FIELDS) and all(type(value) is str for value in row.values()),
               "другая схема или тип пакета")
        key = tuple(row[field] for field in KEY)
        expect(all(key), "пустой ключ пакета")
        numeric = ("held", "target", "change")
        if row["limit_cents"] != "NOT_APPLICABLE":
            numeric += ("limit_cents",)
        expect(all(re.fullmatch(r"-?[0-9]+", row[field]) for field in numeric), "ожидалось целое число", key)
        normalized.append(row | {field: str(int(row[field])) for field in numeric} |
                          {"reserve_usd": decimal_usd(row["reserve_usd"])})
    return [row for _, row in sorted(index(normalized, *KEY).items())]


def book_hashes(records):
    groups = {}
    for row in canonical_rows(records):
        state = row["model"], row["signal"]
        groups.setdefault(state, []).append(row)
    return {state: sha256(csv_bytes(rows, PACKET_FIELDS)).hexdigest() for state, rows in groups.items()}


def verify_packets(records, expected_hashes):
    expect(book_hashes(records) == expected_hashes, "хеш пакета отличается от зафиксированного")


def price_dependency(row):
    """Назначения одной будущей цены в пределах строки решения"""
    state = {field: row[field] for field in KEY}
    held, change = int(row["held"]), int(row["change"])
    order = change != 0
    held_value = "YES" if held else "NO"
    filled_value = "YES" if held + change else "NO"
    return dict(
        **state, limit_check="YES" if order else "NO",
        valuation_if_refused=held_value if order else "NOT_APPLICABLE",
        valuation_if_filled=filled_value if order else "NOT_APPLICABLE",
        valuation_without_order=held_value if not order else "NOT_APPLICABLE",
        source_status="NOT_REQUESTED" if held or order else "NOT_APPLICABLE",
        price_reads="0",
    )
