"""Три закрепленные проекции с проверкой полного состава"""

from collections import Counter
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from pathlib import Path


type Key = tuple[str, int, str, str, str]
REVISION = "7a2a2e0c25919eb5c8f829b69de497cb01bde48e"
ROUND = Path("research/hq_reviews/r90")
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_HASH = "c2c37b77e1c63a1a355d576fc6d29a05340b7dfaad05eb0d77101d6fb37d04d3"
ACCOUNTS = ROUND / "shared/accounts.csv"
POSITIONS = ROUND / "shared/positions.csv"
OUTSIDE = ROUND / "shared/outside.csv"
KEY = ("year", "period", "signal", "start", "end")
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
ISSUES = 16


class InputError(ValueError):
    def __init__(self, source: str, reason: str) -> None:
        super().__init__(f"{source} - {reason}")
        self.source = source
        self.reason = reason


@dataclass(frozen=True)
class Account:
    model: str
    nav_start: Fraction
    nav_end: Fraction
    exit_fee: Fraction
    positions: int
    transitions: int


@dataclass(frozen=True)
class Position:
    ordinal: int
    security_id: str
    replaced: bool
    entry_cents: Fraction | None
    exit_cents: Fraction | None
    accrued_usd: Fraction | None
    outcome: Fraction | None
    status: str
    first_problem: str
    quantities: tuple[int, int, int]

    @property
    def return_domain(self) -> bool:
        return (self.status == "UNKNOWN" and self.entry_cents is not None and self.entry_cents > 0
                and self.exit_cents is not None and self.accrued_usd is None)


@dataclass(frozen=True)
class Period:
    key: Key
    accounts: tuple[Account, ...]
    positions: tuple[Position, ...]


def pinned_bytes(root: Path, path: Path) -> bytes:
    try:
        return (root / path).read_bytes()
    except OSError as error:
        raise InputError(str(path), "вход недоступен") from error


def read_rows(raw: bytes, columns: tuple[str, ...], path: Path) -> list[dict[str, str]]:
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        if reader.fieldnames != list(columns):
            raise InputError(str(path), "не совпали поля и их порядок")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise InputError(str(path), "неверное число полей")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise InputError(str(path), "неверная структура CSV") from error


def row_key(row: dict[str, str]) -> Key:
    year, raw, signal, start, end = (row[name] for name in KEY)
    step = int(raw)
    if (year not in YEARS or not 1 <= step <= 11 or not signal < start < end
            or any(date.fromisoformat(value).isoformat() != value for value in (signal, start, end))
            or year != start[:4] or year != end[:4]):
        raise ValueError(f"{year}/{raw} - неверный календарь")
    return year, step, signal, start, end


def nonnegative_int(text: str) -> int:
    result = int(text)
    if result < 0:
        raise ValueError("ожидалось неотрицательное целое")
    return result


def account_row(row: dict[str, str]) -> Account:
    model = row["model"]
    start, end, fee = (Fraction(row[name]) for name in ("nav_start_usd", "nav_end_usd", "exit_fee_usd"))
    count, transitions = (nonnegative_int(row[name]) for name in ("positions", "transitions"))
    if model not in MODELS or start <= 0 or end <= 0 or fee < 0 or transitions == 0:
        raise ValueError("неверный NAV, модель, комиссия или число переходов")
    return Account(model, start, end, fee, count, transitions)


def position_row(row: dict[str, str], key: Key) -> Position:
    ordinal, sid = nonnegative_int(row["ordinal"]), row["security_id"]
    entry, exit_, accrued, result = (Fraction(row[name]) if row[name] else None
                                     for name in ("entry_cents", "exit_cents", "accrued_usd", "outcome"))
    flag, status, problem = row["replaced"], row["status"], row["first_problem"]
    qh, qb, qm = (nonnegative_int(row[f"q_{m}"]) for m in MODELS)
    if (not sid or flag not in ("0", "1") or status not in ("CONDITIONAL", "UNKNOWN", "STOP")
            or (entry is not None and entry <= 0) or (exit_ is not None and exit_ < 0)
            or (accrued is not None and accrued < 0)):
        raise ValueError(f"{key[2]}/{sid} - неверная цена, ставка или статус")
    if problem and (date.fromisoformat(problem).isoformat() != problem or not key[3] <= problem <= key[4]):
        raise ValueError(f"{key[2]}/{sid} - дата пробела вне интервала")
    if status == "CONDITIONAL":
        if (result is None or entry is None or exit_ is None or accrued is None
                or result != (exit_ - entry + 100 * accrued) / entry):
            raise ValueError(f"{key[2]}/{sid} - условная доходность расходится с ценами или правом")
    elif result is not None:
        raise ValueError(f"{key[2]}/{sid} - у исхода со статусом {status} нет числовой доходности")
    return Position(ordinal, sid, flag == "1", entry, exit_, accrued, result, status, problem, (qh, qb, qm))


def make_period(key: Key, accounts: list[Account], positions: list[Position]) -> Period:
    by_model = {account.model: account for account in accounts}
    if len(accounts) != len(MODELS) or set(by_model) != set(MODELS):
        raise InputError(str(key), "ожидались три разные книги")
    ordered = tuple(sorted(positions, key=lambda row: row.ordinal))
    if ([row.ordinal for row in ordered] != list(range(1, ISSUES + 1))
            or len({row.security_id for row in ordered}) != ISSUES):
        raise InputError(str(key), "нет полного набора из 16 однозначных выпусков")
    books = tuple(by_model[model] for model in MODELS)
    for i, account in enumerate(books):
        if sum(row.quantities[i] > 0 for row in ordered) != account.positions:
            raise InputError(str(key), f"число позиций книги {account.model} расходится с описью")
    if len({book.transitions for book in books}) != 1:
        raise InputError(str(key), "разное число переходов у книг общей даты")
    return Period(key, books, ordered)


def load(root: Path) -> tuple[list[Period], dict[str, str]]:
    raw = pinned_bytes(root, MANIFEST)
    if sha256(raw).hexdigest() != MANIFEST_HASH:
        raise InputError(str(MANIFEST), "не совпал SHA-256 описи")
    expected = {path: digest for digest, path in (line.split() for line in raw.decode().splitlines())}
    blobs, used = {}, {}
    for path in (ACCOUNTS, POSITIONS, OUTSIDE):
        blob = pinned_bytes(root, path)
        digest = sha256(blob).hexdigest()
        if digest != expected.get(str(path)):
            raise InputError(str(path), "не совпал SHA-256 входа")
        blobs[path] = blob
        used[str(path)] = digest
    quantities = tuple(f"q_{model}" for model in MODELS)
    accounts_csv = read_rows(blobs[ACCOUNTS], (*KEY, "model", "nav_start_usd", "nav_end_usd", "exit_fee_usd",
                                             "positions", "transitions"), ACCOUNTS)
    prices_csv = read_rows(blobs[POSITIONS], (*KEY, "ordinal", "security_id", "replaced", "entry_cents", "exit_cents",
                                             "accrued_usd", "outcome", "status", "first_problem", *quantities), POSITIONS)
    if read_rows(blobs[OUTSIDE], (*KEY, "security_id", *quantities), OUTSIDE):
        raise InputError(str(OUTSIDE), "в описи ожидалось отсутствие остатков за составом")
    book_groups: dict[Key, list[Account]] = {}
    position_groups: dict[Key, list[Position]] = {}
    try:
        for row in accounts_csv:
            book_groups.setdefault(row_key(row), []).append(account_row(row))
        for row in prices_csv:
            key = row_key(row)
            position_groups.setdefault(key, []).append(position_row(row, key))
    except (ValueError, ZeroDivisionError) as error:
        raise InputError(str(ROUND), str(error)) from error
    if set(book_groups) != set(position_groups) or Counter(key[0] for key in book_groups) != {year: 11 for year in YEARS}:
        raise InputError(str(ROUND), "не совпали 33 ключа книг и состава")
    periods = [make_period(key, book_groups[key], position_groups[key]) for key in sorted(book_groups)]
    for year in YEARS:
        group = [period for period in periods if period.key[0] == year]
        if [period.key[1] for period in group] != list(range(1, 12)):
            raise InputError(year, "не совпала последовательность периодов")
        for a, b in zip(group, group[1:]):
            if (a.key[4] != b.key[3] or a.key[2] >= b.key[2] or
                    any(left.nav_end != right.nav_start for left, right in zip(a.accounts, b.accounts, strict=True))):
                raise InputError(year, "разрыв стыка дат или NAV")
    return periods, used
