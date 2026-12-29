"""Доступ к закрепленным источникам роли и адресные ошибки входа"""

import csv
import hashlib
import io
from decimal import Decimal, InvalidOperation
from fractions import Fraction


HQ = "research/hq_reviews"
R96 = f"{HQ}/r96"
ROLE = "sol_3"
RESULT = f"{R96}/results/{ROLE}"
BASE = "7e69b4bca9210f83af78c988bae65ef8da7e8334"
MANIFEST = f"{R96}/{ROLE}.sha256"
PATHS = f"{R96}/{ROLE}-paths.txt"
EVENT_KEY = ("year", "signal", "date", "security_id")
SOURCES = {k: f"{HQ}/{p}" for k, p in {
    "gaps": "r85/acceptance/output/summary.csv", "overlap": "r85/acceptance/output/overlap.csv",
    "priority": "r86/acceptance/output/priority.csv", "masked": "r86/acceptance/output/common.csv",
    "prices": "r87/acceptance/output/coverage.csv", "joint": "r87/acceptance/output/joint.csv",
    "cases": "r88/acceptance/output/cases.csv", "correction": "r88/acceptance/output/correction.csv",
    "chapter88": "r88/acceptance/CHAPTER.md",
    "archive_common": "r95/acceptance/output/comparison.csv",
    "flips": "r95/results/sol_3/output/sign_changes.csv", "transfers": "r95/results/sol_3/output/month_transfers.csv",
    "annual": "r95/results/sol_3/output/panel.csv",
}.items()}
ALLOWED = frozenset({
    "AGENTS.md", PATHS, *SOURCES.values(),
    *(f"{HQ}/{cycle}/acceptance/CHAPTER.md" for cycle in ("r85", "r86", "r87", "r95")),
    f"{HQ}/r95/results/sol_3/output/section.md",
    *(f"{R96}/{name}.md" for name in ("ADMISSION", "CONTRACT", "HQ_REVIEW_R96", "PLAN", "README")),
})


class EvidenceIssue(ValueError):
    def __init__(self, path, key, reason, status="STOP"):
        self.item = {"status": status, "source_path": path, "source_key": key, "reason": reason}
        super().__init__(f"{status} {path} {key} {reason}")


def require(condition, alias, key, reason, status="STOP"):
    if not condition:
        raise EvidenceIssue(SOURCES.get(alias, alias), str(key), reason, status)


def number(value, alias, key, parse=Decimal, optional=False):
    if value in ("", "UNKNOWN", None):
        require(optional, alias, key, "Значение отсутствует", "UNKNOWN")
        return None
    try:
        result = parse(value)
        if isinstance(result, Decimal) and not result.is_finite():
            raise ValueError
        return result
    except (ValueError, InvalidOperation, ZeroDivisionError, TypeError) as error:
        raise EvidenceIssue(SOURCES.get(alias, alias), str(key), "Неверная запись числа") from error


def close_to(observed, expected, tolerance, source, key):
    require(abs(observed - expected) <= tolerance, source, key, "Расхождение с принятым расчетом")


def rational(value, alias, key):
    q = number(value, alias, key, parse=Fraction)
    require(q > 0, alias, key, "Отношение для логарифма должно быть положительным")
    return q


class Evidence:
    def __init__(self, root):
        self.buffers, self.issues, self.hashes, self.indexes = {}, {}, {}, {}
        data = self._bytes(root, MANIFEST)
        for line in data.decode("utf-8").splitlines():
            fields = line.split()
            require(len(fields) == 2, MANIFEST, "строка описи", "Неверный формат хеша")
            digest, path = fields
            require(path in ALLOWED and path not in self.hashes, MANIFEST, path,
                    "Путь вне описи роли или повтор")
            require(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest), MANIFEST, path,
                    "Неверный SHA-256")
            self.hashes[path] = digest
        require(self.hashes.keys() == ALLOWED, MANIFEST, "набор файлов", "Неполная опись роли")

        for path, digest in self.hashes.items():
            try:
                content = self._bytes(root, path)
                require(hashlib.sha256(content).hexdigest() == digest, path, "SHA-256",
                        "Содержимое отличается от описи")
                self.buffers[path] = content
            except EvidenceIssue as issue:
                self.issues[path] = issue
        if PATHS in self.buffers:
            known = {line.removeprefix("/") for line in self.buffers[PATHS].decode("utf-8").splitlines()}
            require(known == ALLOWED | {MANIFEST}, PATHS, "набор файлов", "Списки допуска расходятся")

    @staticmethod
    def _bytes(root, relative):
        try:
            return (root / relative).read_bytes()
        except FileNotFoundError as error:
            raise EvidenceIssue(relative, "файл", "Вход отсутствует", "UNKNOWN") from error
        except OSError as error:
            raise EvidenceIssue(relative, "файл", f"Ошибка чтения {type(error).__name__}") from error

    def text(self, alias):
        path = SOURCES[alias]
        if path in self.issues:
            raise self.issues[path]
        try:
            return self.buffers[path].decode("utf-8")
        except UnicodeError as error:
            raise EvidenceIssue(path, "UTF-8", "Неверная кодировка входа") from error

    def table(self, alias, keys):
        name = (alias, keys)
        if name in self.indexes:
            return self.indexes[name]
        lookup = {}
        reader = csv.DictReader(io.StringIO(self.text(alias)), strict=True)
        try:
            header = reader.fieldnames or []
            require(set(keys) <= set(header) and len(header) == len(set(header)), alias, keys,
                    "Неверные ключевые столбцы CSV")
            for row in reader:
                key = tuple(row[k] for k in keys)
                require(None not in row and None not in row.values() and all(key) and key not in lookup,
                        alias, key, "Неполная строка или повтор ключа CSV")
                lookup[key] = row
        except csv.Error as error:
            raise EvidenceIssue(SOURCES[alias], "CSV", "Неверный формат входа") from error
        self.indexes[name] = lookup
        return lookup

    def row(self, alias, keys, values):
        row = self.table(alias, keys).get(values)
        require(row is not None, alias, values, "Нет принятой строки", "UNKNOWN")
        return row
