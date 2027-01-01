"""Один публичный год R67. Снимок сигнала не читает файл исполнений"""

import csv
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "r67/year3/record/record"
BOOKS = "HBM"
PAIRS = ("B-H", "H-M", "B-M")
SIGNALS = (
    "2019-12-31",
    "2020-01-31",
    "2020-02-28",
    "2020-03-31",
    "2020-04-30",
    "2020-05-29",
    "2020-06-30",
    "2020-07-31",
    "2020-08-31",
    "2020-09-30",
    "2020-10-30",
    "2020-11-30",
)
END = "2020-12-30"
FIRST = "2020-06-12"
FEE = Q(3, 10000)


def require(cond, reason):
    if not cond:
        raise ValueError(reason)


def phase(day):
    return "PLAN_CLOSE_3" if day >= FIRST else "MODEL"


def fmt(q, digits=6):
    if q is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        v = (
            Decimal(q.numerator) / Decimal(q.denominator)
            if isinstance(q, Q)
            else Decimal(q)
        )
        require(v.is_finite(), "величина")
        return f"{v:.{digits}f}"


@dataclass(frozen=True)
class Balance:
    date: str
    cash: Q
    pending: Q
    rights: Q
    equity: Q
    nav: Q


@dataclass(frozen=True)
class Decision:
    security: str
    held: int
    mark: Q
    rule: str
    target: int
    raw: int
    sent: int
    limit: Q | None


@dataclass(frozen=True)
class Snapshot:
    book: str
    signal: str
    opening: Balance
    positions: tuple[Decision, ...]


@dataclass(frozen=True)
class Deal:
    security: str
    execution: str
    order: int
    mark: Q
    limit: Q
    fill: int
    price: Q | None
    fee: Q


@dataclass(frozen=True)
class Day:
    closing: Balance
    price: Q
    earned: Q
    commission: Q
    unexplained: Q

    @property
    def date(self):
        return self.closing.date


@dataclass(frozen=True)
class Period:
    snap: Snapshot
    trades: tuple[Deal, ...]
    days: tuple[Day, ...]

    @property
    def closing(self):
        return self.days[-1].closing

    @property
    def signal(self):
        return self.snap.signal

    @property
    def book(self):
        return self.snap.book


def _read(book, name, key, only=None):
    rows = {}
    with (ROOT / "nominal" / book / (name + ".csv")).open(
        newline="", encoding="utf-8"
    ) as file:
        for x in csv.DictReader(file):
            if only and x.get(key[0]) != only:
                continue
            require(
                None not in x
                and None not in x.values()
                and x.get("book", x.get("model")) == book,
                name,
            )
            k = tuple(x[field] for field in key)
            require(k not in rows and all(k), "ключ " + name)
            rows[k] = x
    return rows


def _balance(row):
    d = row["date"]
    require(date.fromisoformat(d).isoformat() == d, "дата")
    b = Balance(
        d,
        *(
            Q(row["archive_" + name + "_usd"])
            for name in ("settled", "unsettled", "rights", "equity", "nav")
        ),
    )
    require(
        b.cash + b.pending + b.rights + b.equity == b.nav and b.nav > 0, "сумма счета"
    )
    return b


def _snap(book, signal, opening, lines):
    positions = []
    for (_, security), row in sorted(lines.items()):
        x = Decision(
            security,
            int(row["held_shares"]),
            Q(row["mark_usd"]),
            row["rule"],
            int(row["target"]),
            int(row["raw"]),
            int(row["sent"]),
            Q(row["limit_usd"]) if row["limit_usd"] else None,
        )
        require(
            x.target - x.held == x.raw
            and x.mark > 0
            and min(x.held, x.target) >= 0
            and x.rule in ("CELL", "HOLD"),
            "цель",
        )
        require(
            bool(x.sent) == (x.limit is not None) and (not x.sent or x.limit > 0),
            "лимит",
        )
        positions.append(x)
    require(positions and opening.date == signal, "пустой сигнал")
    return Snapshot(book, signal, opening, tuple(positions))


def snapshot(book, signal):
    require(book in tuple(BOOKS) and signal in SIGNALS, "сигнал")
    balances = _read(book, "daily", ("date",), signal)
    require((signal,) in balances, "счет на сигнал")
    lines = _read(book, "signals", ("signal", "security_id"), signal)
    return _snap(book, signal, _balance(balances[(signal,)]), lines)


def _deals(snap, submitted, fills, execution):
    result = []
    for x in snap.positions:
        if not x.sent:
            continue
        key = (snap.signal, x.security)
        order = submitted[key]
        fill = fills[key]
        require(
            order["execution"] == fill["execution"] == execution
            and (
                int(order["held_at_signal"]),
                int(order["signed_order"]),
                Q(order["signal_mark_usd"]),
                Q(order["order_limit_usd"]),
            )
            == (x.held, x.sent, x.mark, x.limit),
            "связь подачи",
        )
        q = int(fill["archived_fill"])
        require(0 <= Q(q, x.sent) <= 1, "количество исполнения")
        price = Q(fill["fill_price_usd"]) if q else None
        fee = Q(fill["commission_usd"])
        require(
            (price is None or price > 0) and fee == abs(q) * (price or 0) * FEE,
            "комиссия",
        )
        result.append(
            Deal(x.security, execution, x.sent, x.mark, x.limit, q, price, fee)
        )
    return tuple(result)


@lru_cache(maxsize=1)
def _load():
    report = json.loads((ROOT / "measures.json").read_text())
    require(report["status"] == "OK" and report["last_common"] == END, "архив R67")
    out = {}
    calendar = None
    for book in BOOKS:
        balances = {
            d: _balance(row) for (d,), row in _read(book, "daily", ("date",)).items()
        }
        dates = tuple(balances)
        require(
            len(dates) == 253
            and tuple(sorted(dates)) == dates
            and dates[0] == SIGNALS[0]
            and dates[-1] == END
            and set(SIGNALS) <= set(dates),
            "календарь",
        )
        if calendar is None:
            calendar = dates
        require(dates == calendar, "общие даты")
        rows = report["accounts"][book]["daily"]
        require(tuple(row["date"] for row in rows) == dates, "дневные компоненты")
        days = []
        for d, row in zip(dates, rows, strict=True):
            require(Q(row["nav_micro"], 10**6) == balances[d].nav, "оценка")
            days.append(
                Day(
                    balances[d],
                    *(
                        Q(row[k + "_micro"], 10**6)
                        for k in ("price", "earned", "commission", "unattributed")
                    ),
                )
            )
        keys = ("signal", "security_id")
        signals, submitted, fills = (
            _read(book, name, keys) for name in ("signals", "submitted", "fills")
        )
        require(
            {k[0] for k in signals} == set(SIGNALS)
            and {k for k, x in signals.items() if int(x["sent"])}
            == set(submitted)
            == set(fills),
            "множество заявок",
        )
        for signal, end in zip(SIGNALS, SIGNALS[1:] + (END,), strict=True):
            snap = _snap(
                book,
                signal,
                balances[signal],
                {k: v for k, v in signals.items() if k[0] == signal},
            )
            span = tuple(days[dates.index(signal) + 1 : dates.index(end) + 1])
            trades = _deals(snap, submitted, fills, span[0].date)
            out[book, signal] = Period(snap, trades, span)
    return out


def period(book, signal):
    require(book in tuple(BOOKS) and signal in SIGNALS, "период")
    return _load()[book, signal]


def cases():
    for signal in SIGNALS:
        for book in BOOKS:
            yield period(book, signal)
