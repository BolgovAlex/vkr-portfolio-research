"""Чтение двух закрепленных проекций Sol 1"""

from collections import Counter
import csv
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re

from bounds import METHODS, Case, IssueKey


REVISION = "02c751ef5fe7051a118a6eb96872096a91879f84"
ROUND = Path("research/hq_reviews/r87")
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_HASH = "a067251ff2489f1b350beeeaa12122ff42eb99dd134bc648c4eeed57c8f4923a"
KEYS_FILE = ROUND / "keys.csv"
PRIORITY_FILE = ROUND.parent / "r86/acceptance/output/priority.csv"
KEY_FIELDS = ("year", "signal", "date", "security_id")


class InputError(ValueError):
    def __init__(self, source: str, reason: str) -> None:
        super().__init__(f"{source} - {reason}")
        self.source = source
        self.reason = reason


def read_pinned(root: Path, path: Path) -> bytes:
    try:
        return (root / path).read_bytes()
    except OSError as error:
        raise InputError(str(path), "вход недоступен") from error


def read_rows(raw: bytes, columns: tuple[str, ...], path: Path) -> dict[IssueKey, dict[str, str]]:
    try:
        stream = StringIO(raw.decode("utf-8"), newline="")
        reader = csv.DictReader(stream, strict=True)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or not set(columns).issubset(names):
            raise InputError(str(path), "неверный заголовок")
        rows = {}
        for row in reader:
            if None in row or None in row.values():
                raise InputError(str(path), f"неверное число полей в строке {reader.line_num}")
            y, signal, close, issue = (row[field] for field in KEY_FIELDS)
            if (y not in {"2019", "2021"} or not issue or
                    date.fromisoformat(signal).isoformat() != signal or
                    date.fromisoformat(close).isoformat() != close or close <= signal or close[:4] != y):
                raise InputError(str(path), f"неверный ключ в строке {reader.line_num}")
            key = (y, signal, close, issue)
            if key in rows:
                raise InputError(str(path), f"повтор ключа {'/'.join(key)}")
            rows[key] = row
        return rows
    except InputError:
        raise
    except (UnicodeError, ValueError, csv.Error) as error:
        raise InputError(str(path), "неверная кодировка, дата или структура CSV") from error


def positive_cents(text: str, key: IssueKey, method: str) -> Fraction:
    value = Fraction(text) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text) else Fraction(0)
    if value <= 0:
        raise InputError("/".join(key), f"нужна положительная цена для {method}")
    return value


def read_inputs(root: Path) -> tuple[list[Case], dict[str, str]]:
    manifest = read_pinned(root, MANIFEST)
    if sha256(manifest).hexdigest() != MANIFEST_HASH:
        raise InputError(str(MANIFEST), "не совпал SHA-256 описи")
    expected = {path: digest for digest, path in (line.split() for line in manifest.decode().splitlines())}
    blobs = {}
    used = {}
    for path in (PRIORITY_FILE, KEYS_FILE):
        blob = read_pinned(root, path)
        digest = sha256(blob).hexdigest()
        if digest != expected.get(str(path)):
            raise InputError(str(path), "не совпал SHA-256 входа")
        blobs[path] = blob
        used[str(path)] = digest

    price_fields = tuple(f"{name.lower()}_cents" for name in METHODS)
    priority = read_rows(blobs[PRIORITY_FILE],
                         (*KEY_FIELDS, "price_status", "conditional_cents", *price_fields), PRIORITY_FILE)
    support = read_rows(blobs[KEYS_FILE], (*KEY_FIELDS, "ordinal", "focus"), KEYS_FILE)
    focus = {key for key, row in support.items() if row["focus"] == "1"}
    if len(support) != 307 or focus != set(priority) or len(focus) != 20:
        raise InputError(str(KEYS_FILE), "очередь из 20 ключей не совпала с описью дат")
    if len({key[2] for key in focus}) != 19 or len({key[:3] for key in focus}) != 19:
        raise InputError(str(KEYS_FILE), "ожидались 19 однозначных дат")

    cases = []
    allowed_ordinals = {str(n) for n in range(1, 17)}
    for key, row in sorted(priority.items()):
        prices = {method: positive_cents(row[field], key, method)
                  for method, field in zip(METHODS, price_fields, strict=True) if row[field]}
        status = row["price_status"]
        candidate = prices.get("CANDIDATE")
        conditional = row["conditional_cents"]
        if "PREV" not in prices or candidate is None or candidate.denominator != 1:
            raise InputError("/".join(key), "нет опорной цены или целых центов кандидата")
        if status == "CASH_ONLY" and (not conditional or positive_cents(conditional, key, status) != candidate):
            raise InputError("/".join(key), "условная цена расходится с кандидатом")
        if status not in {"CASH_ONLY", "UNKNOWN"} or (status == "UNKNOWN" and conditional):
            raise InputError("/".join(key), "неизвестный статус допуска цены")
        ordinal = support[key]["ordinal"]
        if ordinal and ordinal not in allowed_ordinals:
            raise InputError("/".join(key), "неверный номер выпуска на сигнале")
        cases.append(Case(key, int(ordinal) if ordinal else None, status, prices))
    if Counter(case.price_status for case in cases) != {"UNKNOWN": 16, "CASH_ONLY": 4}:
        raise InputError(str(PRIORITY_FILE), "не совпало число UNKNOWN и CASH_ONLY")
    return cases, used
