"""Подготовка фиксированных исполнений, NAV и конечных остатков R56"""

import csv
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "ef92c6c694ea962311bb32f1edb5d877db5add13"
SCOPE = "PREFIX_R25_R33"
ASSESSMENT = "MARK_PRICE_EXIT"
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEES = (0, 3, 5, 10, 25, 50)
CENT = 10_000
FIRST, LAST = "2019-12-31", "2020-02-28"
EXECUTIONS = ("2020-01-02", "2020-02-03")
SIGNALS = (FIRST, "2020-01-31")
R56 = "research/hq_reviews/r56/inputs"
HANDOFF, KIT, DAILY, TRADES, TERMINAL, CLAIMS = (
    f"{R56}/{name}" for name in ("handoff.sha256", "kit.csv", "daily.csv", "trades.csv", "terminal.csv", "claims.csv")
)
FILES = (HANDOFF, KIT, DAILY, TRADES, TERMINAL, CLAIMS)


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
        check(path.is_file(), f"отсутствует закрепленный вход {name}")
        check(path.resolve() == path, f"закрепленный вход заменен ссылкой {name}")
        raw[name] = path.read_bytes()
        check(sha256(raw[name]).hexdigest() == hashes[name], f"отличается SHA-256 {name}")
    handoff = {}
    for line in raw[HANDOFF].decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(name not in handoff, f"повтор ключа передачи {name}")
        handoff[name] = digest
    check(handoff == {k: v for k, v in hashes.items() if k != HANDOFF}, "другая опись передачи")
    kit = index(csv_rows(raw[KIT]), "path")
    check(len(kit) == 4 and
          kit.get(("research/hq_reviews/r55/inputs/trades.csv",), {}).get("sha256") == hashes[TRADES],
          "иная опись источников или версия исходных сделок")
    return raw


@dataclass(frozen=True)
class Day:
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int
    status: str


@dataclass(frozen=True)
class Trade:
    held: int
    shares: int
    cents: int

    @property
    def nominal(self):
        return CENT * abs(self.shares) * self.cents


@dataclass(frozen=True)
class Holding:
    symbol: str
    shares: int
    cents: int

    @property
    def nominal(self):
        return CENT * self.shares * self.cents


def read_days(raw):
    indexed = index(csv_rows(raw), "model", "fee_bp", "date")
    dates = tuple(sorted(day for model, rate, day in indexed if (model, rate) == ("H", "0")))
    check(len(dates) == 41 and (dates[0], dates[1], dates[21], dates[22], dates[-1]) ==
          (FIRST, EXECUTIONS[0], SIGNALS[1], EXECUTIONS[1], LAST) and indexed.keys() ==
          {(model, str(rate), day) for model in MODELS for rate in FEES for day in dates}, "другой календарь 738 уровней")
    days = {}
    for (model, fee, date), row in indexed.items():
        cash, pending, rights, equity, nav = (int(row[name + "_micro"]) for name in
                                              ("cash", "pending", "rights", "equity", "nav"))
        value = Day(cash, pending, rights, equity, nav, row["status"])
        check(row["scope"] == SCOPE and value.status in ("FIXED", "PRO_FORMA")
              and value.cash + value.pending + value.rights + value.equity == value.nav and value.nav > 0,
              f"расхождение панели на {model} {fee} {date}")
        days[model, int(fee), date] = value
    return dates, days


def read_trades(raw):
    rows = index(csv_rows(raw), "model", "execution", "security_id")
    dates = dict(zip(EXECUTIONS, SIGNALS, strict=True))
    check(len(rows) == 64, "иной состав 64 исполнений")
    trades = {(model, day): {} for model in MODELS for day in EXECUTIONS}
    for (model, day, sid), row in sorted(rows.items()):
        check((model, day) in trades and row["signal"] == dates[day] and row["scope"] == SCOPE,
              f"иной ключ исполнения {model} {day} {sid}")
        trade = Trade(int(row["held"]), int(row["signed_qty"]), int(row["price_cents"]))
        check(trade.shares != 0 and min(trade.held, trade.held + trade.shares) >= 0 and trade.cents > 0
              and int(row["commission_micro"]) == 3 * trade.nominal // CENT,
              f"несогласованное исполнение {model} {day} {sid}")
        check(day != EXECUTIONS[0] or (trade.shares > 0 and trade.held == 0),
              f"иной вход в первый пакет {model} {sid}")
        trades[model, day][sid] = trade
    check(all(trades.values()), "отсутствует пакет исполнений")
    return trades


def read_terminal(raw, trades):
    rows = index(csv_rows(raw), "model", "security_id")
    check(len(rows) == 30, "иной состав 30 положительных остатков")
    books = {model: {} for model in MODELS}
    marks = {}
    for (model, sid), row in sorted(rows.items()):
        holding = Holding(row["symbol"], int(row["shares"]), int(row["cents"]))
        check(model in books and row["date"] == LAST and row["scope"] == SCOPE
              and min(holding.shares, holding.cents) > 0 and bool(holding.symbol),
              f"иная конечная позиция {model} {sid}")
        mark = holding.symbol, holding.cents
        check(sid not in marks or marks[sid] == mark, f"иная общая отметка выпуска {sid}")
        marks[sid] = mark
        books[model][sid] = holding
    check(len(marks) == 11, "иной набор 11 конечных отметок")
    for model in MODELS:
        residual = {sid: fill.shares for sid, fill in trades[model, EXECUTIONS[0]].items()}
        for sid, fill in trades[model, EXECUTIONS[1]].items():
            check(residual.get(sid, 0) == fill.held, f"иной входящий остаток {model} {sid}")
            residual[sid] = fill.held + fill.shares
        check({sid: qty for sid, qty in residual.items() if qty} ==
              {sid: holding.shares for sid, holding in books[model].items()},
              f"конечный состав расходится с двумя пакетами {model}")
    return books, marks


def verify_values(dates, days, trades, terminal, claims_raw):
    claims = index(csv_rows(claims_raw), "model", "security_id", "ex")
    check(len(claims) == 18, "иной состав 18 открытых прав")
    for (model, sid, ex), row in claims.items():
        check(model in MODELS and ex <= LAST and row["scope"] == SCOPE
              and row["actual_credit"] == row["actual_spendability"] == "UNKNOWN"
              and row["event_key"] == f"{ex}/{sid}" and min(int(row["quantity_before"]), int(row["open_at_end_micro"])) >= 0,
              f"иная запись права {model} {sid} {ex}")
    for model in MODELS:
        equity = sum(holding.nominal for holding in terminal[model].values())
        rights = sum(int(row["open_at_end_micro"]) for (name, _, _), row in claims.items() if name == model)
        cumulative = 0
        for day in dates:
            cumulative += sum(fill.nominal // CENT for fill in trades.get((model, day), {}).values())
            base = days[model, 0, day]
            for fee in FEES:
                state = days[model, fee, day]
                check(state.nav == base.nav - fee * cumulative and (state.equity, state.rights) == (base.equity, base.rights),
                      f"иной ход стоимости при смене тарифа {model} {fee} {day}")
        for fee in FEES:
            last = days[model, fee, LAST]
            check((last.equity, last.rights, last.pending) == (equity, rights, 0),
                  f"конечный баланс расходится с остатками, правами или выручкой {model} {fee}")


def load(root):
    raw = verify(root)
    dates, days = read_days(raw[DAILY])
    trades = read_trades(raw[TRADES])
    terminal, marks = read_terminal(raw[TERMINAL], trades)
    verify_values(dates, days, trades, terminal, raw[CLAIMS])
    return dates, days, trades, terminal, marks
