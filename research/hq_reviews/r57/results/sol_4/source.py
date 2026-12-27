"""Прием закрепленных расчетных входов R57"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

BASE = "2338ce3ca50ca328f7c1d4752f4cd1a4fbb9d1f1"
SCOPE = "PREFIX_R25_R33"
START = "2019-12-31"
END = "2020-02-28"
PACKETS = {START: "2020-01-02", "2020-01-31": "2020-02-03"}
CHECKPOINTS = ("2020-01-02", "2020-01-31", "2020-02-03", END)
MODELS = ("H", "B", "M")
FEES = (3, 10)
CENT_MICRO = 10_000
START_NAV = 100_000 * 1_000_000
BASE_FEE = 3
INPUTS = Path("research/hq_reviews/r57/inputs")
DIGESTS = {
    "daily.csv": "026a2f1c2df0f4a819cd2a87bf2242ec7fdbdb0ef2da7a4898eb408701ccfe4a",
    "trades.csv": "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a",
    "positions.csv": "4e7c531b14dbec2bc6dd084bc94ba1d11dcb907634e9c27c7d69c375ede58cff",
    "rights.csv": "8c97b9827be03a3fbb9965c0ea722f1220d42059df7767ede3b1ce8444798ae5",
}
TRADE_NUMBERS = ("held", "signed_qty", "mark_cents", "limit_cents", "price_cents", "commission_micro")
ACCOUNT_FIELDS = ("cash_micro", "pending_micro", "rights_micro", "equity_micro", "nav_micro")


class InputStop(ValueError):
    """Конфликт или пропуск в обязательном входе"""


@dataclass(frozen=True)
class Case:
    trades: list[dict]
    positions: dict[tuple[str, str], dict[str, int]]
    marks: dict[tuple[str, str], int]
    grants: dict[str, int]
    end_nav: dict[tuple[str, int], int]
    statuses: dict[tuple[str, int], str]

    def equity(self, model, date):
        return CENT_MICRO * sum(
            quantity * self.marks[date, issue]
            for issue, quantity in self.positions[model, date].items()
        )


def source_rows(repo, name):
    try:
        payload = (repo / INPUTS / name).read_bytes()
    except OSError as error:
        raise InputStop(f"Не удалось прочитать вход R57: {name}") from error
    if sha256(payload).hexdigest() != DIGESTS[name]:
        raise InputStop(f"SHA-256 не совпал: {name}")
    rows = list(csv.DictReader(payload.decode("utf-8").splitlines()))
    if any(row["scope"] != SCOPE or row["model"] not in MODELS for row in rows):
        raise InputStop(f"Неподдерживаемая область или книга: {name}")
    return rows


def add_mark(marks, date, issue, cents):
    if cents <= 0 or marks.setdefault((date, issue), cents) != cents:
        raise InputStop(f"Несогласованная цена: {date}, {issue}")


def load_positions(repo):
    positions = {(model, date): {} for model in MODELS for date in CHECKPOINTS}
    marks, symbols = {}, {}
    rows = source_rows(repo, "positions.csv")
    if len(rows) != 120:
        raise InputStop("Ожидалось 120 ненулевых остатков")
    for row in rows:
        model, date, issue, symbol = row["model"], row["date"], row["security_id"], row["symbol"]
        shares, price = int(row["shares"]), int(row["cents"])
        key = model, date
        if (
            key not in positions or shares <= 0 or issue in positions[key]
            or not symbol or symbols.setdefault(issue, symbol) != symbol
        ):
            raise InputStop(f"Конфликт среза позиций: {model}, {date}, {issue}")
        add_mark(marks, date, issue, price)
        positions[key][issue] = shares
    if any(not book for book in positions.values()):
        raise InputStop("Отсутствует полный срез одной из книг")
    return positions, marks, symbols


def load_trades(repo, positions, marks, symbols):
    rows = source_rows(repo, "trades.csv")
    if len(rows) != 64:
        raise InputStop("Ожидалось 64 условные сделки")
    trades, seen = [], set()
    changes = defaultdict(dict)
    for row in rows:
        num = {name: int(row[name]) for name in TRADE_NUMBERS}
        model, signal, date, issue = row["model"], row["signal"], row["execution"], row["security_id"]
        key = model, date, issue
        qty, mark, close, limit = (num[name] for name in ("signed_qty", "mark_cents", "price_cents", "limit_cents"))
        opening = positions.get((model, signal), {}).get(issue, 0)
        if (
            key in seen or PACKETS.get(signal) != date or issue not in symbols or qty == 0
            or num["held"] != opening or opening + qty < 0 or limit <= 0
            or qty * (limit - close) < 0 or BASE_FEE * abs(qty) * close != num["commission_micro"]
        ):
            raise InputStop(f"Конфликт условной сделки: {key}")
        add_mark(marks, signal, issue, mark)
        add_mark(marks, date, issue, close)
        seen.add(key)
        changes[model, date][issue] = qty
        trades.append({**row, **num, "symbol": symbols[issue]})

    for model in MODELS:
        for signal, date in PACKETS.items():
            opening = positions.get((model, signal), {})
            after = dict(opening)
            for issue, qty in changes[model, date].items():
                after[issue] = after.get(issue, 0) + qty
            if {issue: qty for issue, qty in after.items() if qty} != positions[model, date]:
                raise InputStop(f"Остатки не сходятся с условными сделками: {model}, {date}")
        if (positions[model, CHECKPOINTS[0]] != positions[model, CHECKPOINTS[1]]
                or positions[model, CHECKPOINTS[2]] != positions[model, END]):
            raise InputStop(f"Количество изменилось между сохраненными пакетами: {model}")
    return trades


def load_rights(repo):
    grants: dict[str, int] = dict.fromkeys(MODELS, 0)
    opened: dict[str, int] = dict.fromkeys(MODELS, 0)
    seen = set()
    rows = source_rows(repo, "rights.csv")
    if len(rows) != 36:
        raise InputStop("Ожидалось 36 строк прав")
    for row in rows:
        model, key = row["model"], row["event_key"]
        grant, paid, left = (int(row[name]) for name in ("grant_micro", "paid_by_end_micro", "open_at_end_micro"))
        if (model, key) in seen or not (START < row["ex"] <= END) or min(grant, paid, left) < 0 or grant != paid + left:
            raise InputStop(f"Конфликт учета требования: {model}, {key}")
        seen.add((model, key))
        grants[model] += grant
        opened[model] += left
    return grants, opened


def load_anchors(repo, positions, marks, opened):
    nav, statuses, starts = {}, {}, set()
    for row in source_rows(repo, "daily.csv"):
        if row["date"] not in (START, END):
            continue
        model, fee = row["model"], int(row["fee_bp"])
        key = model, fee
        cash, pending, rights, equity, total = (int(row[name]) for name in ACCOUNT_FIELDS)
        status = row["status"]
        if fee not in FEES or status not in {"FIXED", "PRO_FORMA"}:
            raise InputStop(f"Неизвестный тариф или статус: {key}")
        if row["date"] == START:
            if key in starts or (cash, pending, rights, equity, total) != (START_NAV, 0, 0, 0, START_NAV):
                raise InputStop(f"Конфликт начального баланса: {key}")
            starts.add(key)
            continue
        value = CENT_MICRO * sum(qty * marks[END, issue] for issue, qty in positions[model, END].items())
        if key in nav or pending or equity != value or rights != opened[model] or total != cash + rights + equity:
            raise InputStop(f"Конфликт конечного баланса: {key}")
        nav[key], statuses[key] = total, status
    expected = {(model, fee) for model in MODELS for fee in FEES}
    if set(nav) != expected or starts != expected:
        raise InputStop("Нет покрытия нужных ставок на границах")
    return nav, statuses


def load_case(repo):
    positions, marks, symbols = load_positions(repo)
    trades = load_trades(repo, positions, marks, symbols)
    grants, opened = load_rights(repo)
    nav, statuses = load_anchors(repo, positions, marks, opened)
    return Case(trades, positions, marks, grants, nav, statuses)
