"""Прием чисел из закрепленных производных таблиц"""

import csv
from fractions import Fraction
from pathlib import Path

HQ = Path("research/hq_reviews")
SOURCE_SHA = "7e69b4bca9210f83af78c988bae65ef8da7e8334"
ROLE_PATH = HQ / "r96/results/sol_4"
MANIFEST = HQ / "r96/sol_4.sha256"
ZERO = Fraction(0)
BP = 10_000
FEE = Fraction(3, BP)


class EvidenceIssue(ValueError):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise EvidenceIssue("STOP", reason)


def records(root: Path, relative: Path) -> list[dict[str, str]]:
    try:
        with (root / relative).open(newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))
    except FileNotFoundError as error:
        raise EvidenceIssue("UNKNOWN", f"Нет источника {relative}") from error


def indexed(rows, fields: tuple[str, ...]) -> dict[tuple[str, ...], dict[str, str]]:
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields)
        except KeyError as error:
            raise EvidenceIssue("UNKNOWN", f"Нет ключевого поля {error.args[0]}") from error
        require(all(key), f"Пустой ключ {fields}")
        require(key not in result, f"Дубликат ключа {key}")
        result[key] = row
    return result


def numeric(row: dict[str, str], field: str) -> Fraction:
    raw = row.get(field)
    if raw in (None, "", "UNKNOWN"):
        raise EvidenceIssue("UNKNOWN", f"Нет численного поля {field}")
    try:
        return Fraction(raw)
    except (ValueError, ZeroDivisionError) as error:
        raise EvidenceIssue("STOP", f"Некорректное число поля {field}") from error


def integer(row: dict[str, str], field: str) -> int:
    amount = numeric(row, field)
    require(amount.denominator == 1, f"Нецелое поле {field}")
    return int(amount)


def key_row(rows, key):
    if key not in rows:
        raise EvidenceIssue("UNKNOWN", f"Нет записи {key}")
    return rows[key]


def exact(value) -> str:
    return "" if value is None else str(value)


def claim_number(value) -> str:
    return "UNKNOWN" if value in ("", None, "UNKNOWN") else format(Fraction(value), ".12f").rstrip("0").rstrip(".")


def verdict(issue: EvidenceIssue | None = None) -> dict[str, str]:
    return {"status": issue.status, "reason": issue.reason} if issue else {"status": "OK", "reason": ""}
