"""Закрепленные остатки и оценки на правой границе R56."""

import csv
from hashlib import sha256
from pathlib import Path

BASE = "ef92c6c694ea962311bb32f1edb5d877db5add13"
SCOPE = "PREFIX_R25_R33"
VALUATION = "CONDITIONAL_EXIT_VALUATION"
DATE = "2020-02-28"
MODELS = ("H", "B", "M")
FEES = (0, 3, 5, 10, 25, 50)
CENT_MICRO = 10_000
DEPTH_GRID = (0, 1, 10, 25, 50, 100)
STEP_GRID = (0, 1, 5, 10, 25, 50, 100)
INPUTS = Path("research/hq_reviews/r56/inputs")
DIGESTS = {
    "terminal.csv": "581c2218a39f51c262a147f345cad766255ae75d9c98b95a764be3086666509c",
    "daily.csv": "a91787287665b5191d87bae823f21be23c38de7c0038266d5ad8083137aabfe2",
}
AMOUNTS = ("cash_micro", "pending_micro", "rights_micro", "equity_micro", "nav_micro")


class InputStop(ValueError):
    """Нет доказательства целостности зависимого входа."""


def source_rows(repo, name):
    try:
        payload = (repo / INPUTS / name).read_bytes()
    except OSError as error:
        raise InputStop(f"Не удалось прочитать вход R56: {name}") from error
    if sha256(payload).hexdigest() != DIGESTS[name]:
        raise InputStop(f"SHA-256 не совпал: {name}")
    return csv.DictReader(payload.decode("utf-8").splitlines())


def load_terminal(repo):
    books: dict[str, dict[str, int]] = {model: {} for model in MODELS}
    marks: dict[str, int] = {}
    symbols: dict[str, str] = {}
    rows = 0
    for row in source_rows(repo, "terminal.csv"):
        model, issue, symbol = row["model"], row["security_id"], row["symbol"]
        shares, price = int(row["shares"]), int(row["cents"])
        if (
            row["date"] != DATE or row["scope"] != SCOPE or model not in books
            or shares <= 0 or price <= 0 or issue in books[model] or not symbol
            or marks.setdefault(issue, price) != price or symbols.setdefault(issue, symbol) != symbol
        ):
            raise InputStop(f"Конфликт конечного остатка: {model}, {issue}")
        books[model][issue] = shares
        rows += 1
    if rows != 30 or len(marks) != 11 or any(not book for book in books.values()):
        raise InputStop("Ожидалось 30 остатков по 11 выпускам в трех книгах")
    return books, marks, symbols


def book_nominal(book, marks):
    return sum(quantity * marks[issue] for issue, quantity in book.items())


def load_states(repo, books, marks):
    states = {}
    equity = {model: CENT_MICRO * book_nominal(book, marks) for model, book in books.items()}
    for row in source_rows(repo, "daily.csv"):
        if row["date"] != DATE:
            continue
        model, fee = row["model"], int(row["fee_bp"])
        status = row["status"]
        amounts = {name: int(row[name]) for name in AMOUNTS}
        cash, pending, rights, stock, nav = (amounts[name] for name in AMOUNTS)
        if (
            row["scope"] != SCOPE or model not in equity or fee not in FEES or (model, fee) in states
            or status not in {"FIXED", "PRO_FORMA"} or pending != 0
            or stock != equity[model] or nav != cash + rights + stock
        ):
            raise InputStop(f"Конфликт конечного учета: {model}, {fee}")
        states[model, fee] = {**row, **amounts, "fee_bp": fee}
    if set(states) != {(model, fee) for model in MODELS for fee in FEES}:
        raise InputStop("Нет полного покрытия конечных состояний по тарифам")
    return states
