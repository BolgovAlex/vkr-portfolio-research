"""Чтение трех опубликованных проекций в пределах описи Sol 1"""

from collections import Counter
import csv
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re

from limits import BASE_METHODS, Issue, IssueKey


REVISION = "87e457c4bdab16c382b648de9e16c4ba718dc0ac"
ROUND = Path("research/hq_reviews/r88")
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_HASH = "dfa14d98d7c71da38fee5a4c085be45831da219a75f80eb676c27dafc1de3f09"
PRIORITY = ROUND.parent / "r86/acceptance/output/priority.csv"
JOINT = ROUND.parent / "r87/acceptance/output/joint.csv"
REFERENCE = ROUND / "shared/reference.csv"
KEY = ("year", "signal", "date", "security_id")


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
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or not set(columns).issubset(names):
            raise InputError(str(path), "неверный заголовок")
        rows = {}
        for row in reader:
            if None in row or None in row.values():
                raise InputError(str(path), f"число полей в строке {reader.line_num}")
            y, signal, close, issue = (row[field] for field in KEY)
            if (not issue or y not in {"2019", "2021"} or close[:4] != y or close <= signal or
                    date.fromisoformat(signal).isoformat() != signal or date.fromisoformat(close).isoformat() != close):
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


def positive(text: str, key: IssueKey, field: str) -> Fraction:
    value = Fraction(text) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text) else Fraction(0)
    if value <= 0:
        raise InputError("/".join(key), f"нужно положительное десятичное значение {field}")
    return value


def read_inputs(root: Path) -> tuple[list[Issue], dict[str, str]]:
    manifest = read_pinned(root, MANIFEST)
    if sha256(manifest).hexdigest() != MANIFEST_HASH:
        raise InputError(str(MANIFEST), "не совпал SHA-256 описи")
    expected = {path: digest for digest, path in (line.split() for line in manifest.decode().splitlines())}
    blobs = {}
    used = {}
    for path in (PRIORITY, JOINT, REFERENCE):
        blob = read_pinned(root, path)
        digest = sha256(blob).hexdigest()
        if digest != expected.get(str(path)):
            raise InputError(str(path), "не совпал SHA-256 входа")
        blobs[path] = blob
        used[str(path)] = digest

    price_fields = tuple(f"{name.lower()}_cents" for name in BASE_METHODS)
    priority = read_rows(blobs[PRIORITY], (*KEY, "price_status", "rate_usd", *price_fields), PRIORITY)
    joint = read_rows(blobs[JOINT], (*KEY, "symbol", "candidate_cents"), JOINT)
    ref = read_rows(blobs[REFERENCE], (*KEY, "symbol", "basis", "identity", "price_status_r86", "model_rate_usd"), REFERENCE)
    if set(ref) != set(priority) or set(ref) != set(joint) or Counter(key[0] for key in ref) != {"2019": 10, "2021": 10}:
        raise InputError(str(REFERENCE), "очередь из 20 ключей по годам не совпала")
    if len({key[:3] for key in ref}) != 19 or len({key[2] for key in ref}) != 19:
        raise InputError(str(REFERENCE), "ожидались 19 однозначных дат")
    issues = []
    for key, row in sorted(ref.items()):
        saved = priority[key]
        prices = {method: positive(saved[field], key, field)
                  for method, field in zip(BASE_METHODS, price_fields, strict=True) if saved[field]}
        p0, candidate = prices.get("PREV"), prices.get("CANDIDATE")
        old = joint[key]
        if (p0 is None or candidate is None or not row["symbol"] or old["symbol"] != row["symbol"] or
                positive(old["candidate_cents"], key, "candidate_cents") != candidate or
                row["price_status_r86"] != saved["price_status"]):
            raise InputError("/".join(key), "не совпал выпуск, опорная цена или статус")
        rate = positive(row["model_rate_usd"], key, "model_rate_usd") if row["model_rate_usd"] else None
        if row["basis"] == "R86" and rate != positive(saved["rate_usd"], key, "rate_usd"):
            raise InputError("/".join(key), "не совпала сохраненная ставка R86")
        issues.append(Issue(key, row["symbol"], p0, rate, row["basis"], row["identity"], row["price_status_r86"], prices))
    return issues, used
