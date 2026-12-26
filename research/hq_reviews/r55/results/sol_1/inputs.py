"""Подготовка фиксированных исполнений, NAV и остатка R55"""

import csv
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "67b2c1b47552c8530e46032b867a209c2a574e22"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M")
FEES = (0, 3, 5, 10, 25, 50)
CENT = 10_000
START = 100_000_000_000
SIGNALS = ("2019-12-31", "2020-01-31")
EXECUTIONS = ("2020-01-02", "2020-02-03")
LAST = "2020-02-28"
SNAPSHOTS = (EXECUTIONS[0], SIGNALS[1], EXECUTIONS[1], LAST)
R55 = "research/hq_reviews/r55/inputs"
HANDOFF, KIT, DAYS, TRADES, POSITIONS, NEXT = (
    f"{R55}/{name}" for name in ("handoff.sha256", "kit.csv", "days.csv", "trades.csv", "positions.csv", "next_buys.csv")
)
FILES = (HANDOFF, KIT, DAYS, TRADES, POSITIONS)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def csv_rows(raw):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    fields = reader.fieldnames or []
    check(fields and len(set(fields)) == len(fields) and all(fields), "неверный заголовок CSV")
    rows = list(reader)
    check(all(None not in row and None not in row.values() for row in rows), "другая схема строки CSV")
    return rows


def index(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[column] for column in columns)
        check(key not in result, f"повтор ключа {key}")
        result[key] = row
    return result


def verify(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    check(manifest["revision"] == BASE and manifest["scope"] == SCOPE and hashes.keys() == set(FILES),
          "другая ревизия или опись Сол 1")
    raw = {}
    for name in FILES:
        path = root / name
        check(path.is_file(), f"UNKNOWN отсутствует закрепленный вход {name}")
        check(path.resolve() == path, f"закрепленный вход заменен ссылкой {name}")
        raw[name] = path.read_bytes()
        check(sha256(raw[name]).hexdigest() == hashes[name], f"отличается SHA-256 {name}")
    handoff = {}
    for line in raw[HANDOFF].decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(name not in handoff, f"повтор ключа передачи {name}")
        handoff[name] = digest
    expected = (KIT, DAYS, TRADES, POSITIONS)
    check(handoff.keys() == {*expected, NEXT} and all(handoff[name] == hashes[name] for name in expected),
          "другая опись передачи")
    kit = index(csv_rows(raw[KIT]), "path")
    check(len(kit) == 6 and
          kit.get(("research/hq_reviews/r50/inputs/trades.csv",), {}).get("sha256") == hashes[TRADES],
          "иная опись источников или версия исходных сделок")
    return raw


@dataclass(frozen=True)
class Day:
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int


@dataclass(frozen=True)
class Trade:
    security_id: str
    held: int
    shares: int
    price: int
    limit: int

    @property
    def units(self):
        return abs(self.shares) * self.price

    @property
    def action(self):
        if self.shares > 0:
            return "BUY"
        return "FULL_SALE" if -self.shares == self.held else "PARTIAL_SALE"


@dataclass(frozen=True)
class Position:
    symbol: str
    shares: int
    cents: int

    @property
    def value(self):
        return CENT * self.shares * self.cents


def read_days(raw):
    rows = index(csv_rows(raw), "model", "step")
    check(rows.keys() == {(model, str(step)) for model in MODELS for step in range(41)}, "иной состав 123 уровней")
    dates = tuple(rows["M", str(step)]["date"] for step in range(41))
    check(tuple(sorted(set(dates))) == dates and
          (dates[0], dates[1], dates[21], dates[22], dates[-1]) ==
          (SIGNALS[0], EXECUTIONS[0], SIGNALS[1], EXECUTIONS[1], LAST), "другой календарь")
    days = {}
    for model in MODELS:
        for step, date in enumerate(dates):
            row = rows[model, str(step)]
            value = Day(*(int(row[key + "_micro"]) for key in ("cash", "pending", "rights", "equity", "nav")))
            check(row["date"] == date and row["scope"] == SCOPE and row["source"] == ("R25" if step <= 22 else "R33")
                  and value.cash + value.pending + value.rights + value.equity == value.nav and value.nav > 0,
                  f"расхождение панели на {model} {date}")
            days[model, date] = value
        check(days[model, SIGNALS[0]] == Day(START, 0, 0, 0, START), f"иной старт книги {model}")
    return dates, days


def read_trades(raw):
    rows = index(csv_rows(raw), "model", "execution", "security_id")
    dates = dict(zip(EXECUTIONS, SIGNALS, strict=True))
    check(len(rows) == 64, "иной состав 64 исполнений")
    trades = {(model, date): [] for model in MODELS for date in EXECUTIONS}
    for (model, date, sid), row in sorted(rows.items()):
        check((model, date) in trades and row["signal"] == dates[date] and row["scope"] == SCOPE,
              f"иной ключ исполнения {model} {date} {sid}")
        trade = Trade(sid, *(int(row[name]) for name in ("held", "signed_qty", "price_cents", "limit_cents")))
        check(trade.shares != 0 and min(trade.held, trade.held + trade.shares) >= 0
              and min(trade.limit, trade.price) > 0 and int(row["commission_micro"]) == 3 * trade.units
              and (trade.price <= trade.limit if trade.shares > 0 else trade.price >= trade.limit),
              f"несогласованное исполнение {model} {date} {sid}")
        check(date != EXECUTIONS[0] or (trade.shares > 0 and trade.held == 0),
              f"в первом пакете появились позиции до покупки {model} {sid}")
        trades[model, date].append(trade)
    check(all(trades.values()), "UNKNOWN отсутствует пакет исполнений")
    return trades


def read_positions(raw, days, trades):
    rows = index(csv_rows(raw), "model", "date", "security_id")
    check(len(rows) == 120, "иной состав 120 положительных остатков")
    positions = {(model, date): {} for model in MODELS for date in SNAPSHOTS}
    for (model, date, sid), row in sorted(rows.items()):
        position = Position(row["symbol"], int(row["shares"]), int(row["cents"]))
        check((model, date) in positions and row["scope"] == SCOPE and min(position.shares, position.cents) > 0
              and bool(position.symbol), f"иная позиция {model} {date} {sid}")
        positions[model, date][sid] = position
    for (model, date), book in positions.items():
        check(sum(position.value for position in book.values()) == days[model, date].equity,
              f"оценка акций не сходится с панелью на {model} {date}")
    for model in MODELS:
        first = {trade.security_id: trade.shares for trade in trades[model, EXECUTIONS[0]]}
        second = first.copy()
        for trade in trades[model, EXECUTIONS[1]]:
            check(first.get(trade.security_id, 0) == trade.held, f"иной остаток до второго пакета {model} {trade.security_id}")
            second[trade.security_id] = trade.held + trade.shares
        end = {sid: shares for sid, shares in second.items() if shares}
        for date, expected in zip(SNAPSHOTS, (first, first, end, end), strict=True):
            check({sid: qty.shares for sid, qty in positions[model, date].items()} == expected,
                  f"позиции расходятся с фиксированными исполнениями {model} {date}")
    return positions


def load(root):
    files = verify(root)
    dates, days = read_days(files[DAYS])
    trades = read_trades(files[TRADES])
    return dates, days, trades, read_positions(files[POSITIONS], days, trades)
