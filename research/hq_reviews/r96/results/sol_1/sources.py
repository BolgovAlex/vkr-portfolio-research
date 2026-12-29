"""Чтение только принятых таблиц из описи R96 Sol 1"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path


REVISION = "7e69b4bca9210f83af78c988bae65ef8da7e8334"
ROLE = "sol_1"
ROUND = Path("research/hq_reviews/r96")
ROLE_DIR = ROUND / "results" / ROLE
MANIFEST_SHA256 = "7a828feaf33716ae3f453c9e83183c8d367ed671c084143b819764593f8f4b0c"
REVIEW = Path("research/hq_reviews")
SYNTH = REVIEW / "r93/acceptance"
ARCHIVE = REVIEW / "r95/acceptance"
SYNTH_YEARS = ("2019", "2021")
ARCHIVE_YEARS = ("2019", "2020", "2021")
PAIR = "H-M"
MODELS = ("H", "M")
SECURITY = "CUSIP.ZZ0000016"
CASES = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")
SESSIONS = 252
START_USD = 100_000
CENT_MICRO = 10_000
USD_MICRO = 1_000_000
FEE = Fraction(3, 10_000)
CAP = Fraction(1, 10)
GAMMA = 3
SCENARIOS = 60


@dataclass(frozen=True)
class Issue:
    status: str
    key: str
    reason: str


class EvidenceError(Exception):
    def __init__(self, status: str, key: str, reason: str):
        super().__init__(f"{key} - {reason}")
        self.issue = Issue(status, key, reason)


def require(condition, key: str, reason: str, *, status="STOP"):
    if not condition:
        raise EvidenceError(status, key, reason)


def source_path(name: str) -> Path:
    folder = ARCHIVE if name in {"comparison", "intervals", "archive_text"} else SYNTH
    return folder / ("CHAPTER.md" if name.endswith("_text") else f"output/{name}.csv")


KEY_FIELDS = {
    "first": ("year", "model", "signal", "security_id", "mode"),
    "lots": ("year", "model", "signal", "security_id"),
    "orders": ("year", "model", "signal", "security_id"),
    "positions": ("year", "model", "date", "security_id"),
    "claim_pairs": ("year", "pair", "security_id", "origin", "kind"),
    "trace": ("year", "pair", "date"),
    "checkpoints": ("year", "pair", "point"),
    "pairs": ("year", "pair"),
    "books": ("year", "model"),
    "channels": ("year", "pair"),
    "comparison": ("year", "pair"),
    "intervals": ("year", "pair", "block"),
}


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.cache = {}
        self.seen = {}
        self.hashes = None

    def pinned(self, relative: Path) -> bytes:
        key = relative.as_posix()
        target = MANIFEST_SHA256 if relative == ROUND / "sol_1.sha256" else (self.hashes or {}).get(key)
        require(target is not None, key, "источник вне описи роли")
        try:
            data = (self.root / relative).read_bytes()
        except OSError:
            raise EvidenceError("UNKNOWN", key, "закрепленный источник недоступен") from None
        require(sha256(data).hexdigest() == target, key, "SHA-256 отличается от описи")
        self.seen[key] = target
        return data

    def raw(self, name: str) -> bytes:
        if self.hashes is None:
            manifest = self.pinned(ROUND / "sol_1.sha256").decode("utf-8")
            self.hashes = {path: digest for digest, path in (line.split() for line in manifest.splitlines())}
        return self.pinned(source_path(name))

    def table(self, name: str) -> dict:
        if name in self.cache:
            return self.cache[name]
        fields = KEY_FIELDS[name]
        rows = {}
        raw = self.raw(name)
        try:
            reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
            header = reader.fieldnames or []
            require(len(set(header)) == len(header), name, "повтор имени колонки")
            require(set(fields).issubset(header), name, "нет полей ключа", status="UNKNOWN")
            for entry in reader:
                require(None not in entry, name, "лишнее поле CSV")
                key = tuple(entry[field] for field in fields)
                require(all(key), name, "обязательный ключ отсутствует", status="UNKNOWN")
                require(key not in rows, f"{name}/{key_text(key)}", "повтор ключа")
                rows[key] = entry
        except (csv.Error, UnicodeError) as error:
            raise EvidenceError("STOP", name, str(error)) from None
        self.cache[name] = rows
        return rows

    def row(self, name: str, *key: str) -> dict:
        row = self.table(name).get(key)
        require(row is not None, f"{name}/{key_text(key)}", "обязательная строка отсутствует", status="UNKNOWN")
        return row


def key_text(values) -> str:
    return "/".join(map(str, values))


def field(row: dict, key: str, name: str) -> str:
    value = row.get(name)
    require(value is not None and value != "", f"{key}/{name}", "значение отсутствует", status="UNKNOWN")
    return value


def number(row: dict, key: str, name: str) -> Fraction:
    value = field(row, key, name)
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError):
        raise EvidenceError("STOP", f"{key}/{name}", "неверное точное число") from None


def integer(row: dict, key: str, name: str) -> int:
    result = number(row, key, name)
    require(result.denominator == 1, f"{key}/{name}", "ожидается целое число")
    return result.numerator


def usd(micro: int) -> Fraction:
    return Fraction(micro, USD_MICRO)
