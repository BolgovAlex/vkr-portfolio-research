"""Подготовка фиксированных количеств и общих отметок R57"""

import csv
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "2338ce3ca50ca328f7c1d4752f4cd1a4fbb9d1f1"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEES = (3, 10)
CENT = 10_000
FIRST, ENTRY, INTERIM, SECOND, LAST = "2019-12-31", "2020-01-02", "2020-01-31", "2020-02-03", "2020-02-28"
SNAPSHOTS = (ENTRY, INTERIM, SECOND, LAST)
R57 = "research/hq_reviews/r57/inputs"
HANDOFF, KIT, DAILY, TRADES, POSITIONS, RIGHTS = (
    f"{R57}/{name}" for name in ("handoff.sha256", "kit.csv", "daily.csv", "trades.csv", "positions.csv", "rights.csv")
)
FILES = (HANDOFF, KIT, DAILY, TRADES, POSITIONS, RIGHTS)
START = 100_000_000_000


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
          kit.get(("research/hq_reviews/r56/inputs/trades.csv",), {}).get("sha256") == hashes[TRADES] and
          kit.get(("research/hq_reviews/r55/inputs/positions.csv",), {}).get("sha256") == hashes[POSITIONS],
          "иные версии исходных сделок или остатков")
    return raw


@dataclass(frozen=True)
class Day:
    equity: int
    nav: int
    rights: int
    status: str


@dataclass(frozen=True)
class Trade:
    held: int
    change: int
    price: int

    @property
    def units(self):
        return abs(self.change) * self.price


def read_days(raw):
    rows = index(csv_rows(raw), "model", "fee_bp", "date")
    dates = tuple(sorted(day for model, rate, day in rows if (model, rate) == ("H", "3")))
    check(len(dates) == 41 and (dates[0], dates[1], dates[21], dates[22], dates[-1]) ==
          (FIRST, ENTRY, INTERIM, SECOND, LAST) and rows.keys() ==
          {(model, str(rate), day) for model in MODELS for rate in FEES for day in dates}, "другой календарь 246 уровней")
    states = {}
    for (model, fee, date), row in rows.items():
        cash, pending, rights, equity, nav = (int(row[name + "_micro"]) for name in
                                              ("cash", "pending", "rights", "equity", "nav"))
        status = row["status"]
        check(row["scope"] == SCOPE and status in ("FIXED", "PRO_FORMA") and nav == cash + pending + rights + equity
              and nav > 0 and (date != FIRST or (cash, pending, rights, equity, nav) == (START, 0, 0, 0, START)),
              f"расхождение панели на {model} {fee} {date}")
        states[model, int(fee), date] = Day(equity, nav, rights, status)
    return states


def read_trades(raw):
    rows = index(csv_rows(raw), "model", "execution", "security_id")
    signals = {ENTRY: FIRST, SECOND: INTERIM}
    check(len(rows) == 64, "иной состав 64 исполнений")
    trades = {(model, day): {} for model in MODELS for day in signals}
    for (model, day, sid), row in sorted(rows.items()):
        check((model, day) in trades and row["signal"] == signals[day] and row["scope"] == SCOPE,
              f"иной ключ исполнения {model} {day} {sid}")
        trade = Trade(int(row["held"]), int(row["signed_qty"]), int(row["price_cents"]))
        check(trade.change != 0 and min(trade.held, trade.held + trade.change) >= 0 and trade.price > 0
              and int(row["commission_micro"]) == 3 * trade.units, f"иной номинал или расход {model} {day} {sid}")
        check(day != ENTRY or (trade.held == 0 and trade.change > 0), f"иной вход в первый пакет {model} {sid}")
        trades[model, day][sid] = trade
    check(all(trades.values()), "отсутствует пакет исполнений")
    return trades


def register(mapping, key, value):
    check(key not in mapping or mapping[key] == value, f"расхождение общего значения {key}")
    mapping[key] = value


def read_positions(raw, trades, days):
    rows = index(csv_rows(raw), "model", "date", "security_id")
    check(len(rows) == 120, "иной состав 120 положительных остатков")
    holdings = {(model, day): {} for model in MODELS for day in SNAPSHOTS}
    symbols, quotes = {}, {}
    for (model, day, sid), row in sorted(rows.items()):
        shares, cents = int(row["shares"]), int(row["cents"])
        check((model, day) in holdings and row["scope"] == SCOPE and min(shares, cents) > 0
              and bool(row["symbol"]), f"иная позиция {model} {day} {sid}")
        holdings[model, day][sid] = shares
        register(symbols, sid, row["symbol"])
        register(quotes, (day, sid), cents)
    for model in MODELS:
        first = {sid: fill.change for sid, fill in trades[model, ENTRY].items()}
        second = first.copy()
        for sid, fill in trades[model, SECOND].items():
            check(first.get(sid, 0) == fill.held, f"иной остаток до второго пакета {model} {sid}")
            second[sid] = fill.held + fill.change
        end = {sid: qty for sid, qty in second.items() if qty}
        for day, expected in zip(SNAPSHOTS, (first, first, end, end), strict=True):
            check(holdings[model, day] == expected, f"остатки расходятся с фиксированными исполнениями {model} {day}")
            eq = sum(quantity * quotes[day, sid] * CENT for sid, quantity in expected.items())
            check(all(days[model, fee, day].equity == eq for fee in FEES), f"не сходятся оценки акций {model} {day}")
        for day in (ENTRY, SECOND):
            for sid, trade in trades[model, day].items():
                register(quotes, (day, sid), trade.price)
    return holdings, symbols, quotes


def read_rights(raw, holdings, days):
    rows = index(csv_rows(raw), "model", "ex", "security_id")
    check(len(rows) == 36, "иной состав 36 строк прав")
    income = dict.fromkeys(MODELS, 0)
    balances = dict.fromkeys(MODELS, 0)
    for (model, ex, sid), row in rows.items():
        check(model in MODELS and ENTRY <= ex <= LAST and row["scope"] == SCOPE
              and row["event_key"] == f"{ex}/{sid}" and row["actual_credit"] == row["actual_spendability"] == "UNKNOWN",
              f"иная запись права {model} {ex} {sid}")
        quantity, rate, grant, paid, left = (int(row[name]) for name in
                                             ("quantity_before", "per_share_micro", "grant_micro",
                                              "paid_by_end_micro", "open_at_end_micro"))
        expected = 0 if ex == ENTRY else holdings[model, ENTRY if ex <= SECOND else SECOND].get(sid, 0)
        check(quantity == expected and min(rate, paid, left) >= 0 and grant == quantity * rate == paid + left,
              f"иная сумма права {model} {ex} {sid}")
        income[model] += grant
        balances[model] += left
    check(all(days[model, fee, LAST].rights == balances[model] for model in MODELS for fee in FEES),
          "открытые права не сходятся с конечными уровнями")
    return income


def load(root):
    raw = verify(root)
    days, trades = read_days(raw[DAILY]), read_trades(raw[TRADES])
    holdings, symbols, quotes = read_positions(raw[POSITIONS], trades, days)
    return days, trades, holdings, symbols, quotes, read_rights(raw[RIGHTS], holdings, days)
