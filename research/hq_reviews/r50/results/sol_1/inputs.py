"""Подготовка семи закрепленных входов Сол 1"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "1b3f2083aa4c56c84b97b6c91c85a1b9a24aa9b8"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M")
HQ = "research/hq_reviews"
R50 = f"{HQ}/r50/inputs"
JANUARY = f"{HQ}/r21/market/2019-12-31"
HANDOFF, KIT, PANEL, TRADES = (f"{R50}/{name}" for name in
                              ("handoff.sha256", "kit.csv", "panel.csv", "trades.csv"))
MARKS, CLOSES, EVENTS = (f"{JANUARY}/{name}.csv" for name in ("marks", "closes", "events"))
FILES = (HANDOFF, KIT, PANEL, TRADES, MARKS, CLOSES, EVENTS)
MONEY = 1_000_000
CENT = 10_000
POINTS = {0: "2019-12-31", 1: "2020-01-02", 21: "2020-01-31", 22: "2020-02-03",
          23: "2020-02-04", 40: "2020-02-28"}


class InputError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def check(condition, message, key=(), status="STOP"):
    if not condition:
        raise InputError(status, f"{message} {' '.join(map(str, key))}".rstrip())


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
        check(key not in result, "повтор ключа", key)
        result[key] = row
    return result


def verify(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    check(manifest["revision"] == BASE and manifest["scope"] == SCOPE and set(FILES) == hashes.keys(),
          "другая ревизия или опись Сол 1")
    raw = {}
    for name in FILES:
        path = root / name
        check(path.is_file(), "отсутствует закрепленный вход", (name,), "UNKNOWN")
        check(path.resolve() == path, "закрепленный вход заменен ссылкой", (name,))
        data = path.read_bytes()
        check(sha256(data).hexdigest() == hashes[name], "отличается SHA-256", (name,))
        raw[name] = data
    handoff = {}
    for line in raw[HANDOFF].decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(name not in handoff, "повтор ключа передачи", (name,))
        handoff[name] = digest
    check(handoff == {name: hashes[name] for name in (KIT, PANEL, TRADES)}, "другая опись передачи")
    kit = index(csv_rows(raw[KIT]), "path")
    check(len(kit) == 16, "другой состав описи штаба")
    for name in (MARKS, CLOSES, EVENTS):
        check(kit.get((name,), {}).get("sha256") == hashes[name], "другой январский вход", (name,))
    return raw


@dataclass(frozen=True)
class Level:
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int


@dataclass(frozen=True)
class Trade:
    execution: str
    sid: str
    held: int
    qty: int
    cents: int
    fee: int

    @property
    def notional(self):
        return abs(self.qty) * self.cents * CENT


def read_panel(raw):
    rows = index(csv_rows(raw), "model", "step")
    keys = {(model, str(step)) for model in MODELS for step in range(41)}
    check(rows.keys() == keys, "неполный набор 123 уровней", sorted(rows.keys() ^ keys)[:1])
    dates = tuple(rows["M", str(step)]["date"] for step in range(41))
    check(dates == tuple(sorted(set(dates))) and all(dates[i] == day for i, day in POINTS.items()),
          "другая последовательность общих закрытий")
    levels = {model: [] for model in MODELS}
    for model in MODELS:
        for step, date in enumerate(dates):
            row = rows[model, str(step)]
            expected_source = "R25" if step <= 22 else "R33"
            check((row["date"], row["source"], row["scope"]) == (date, expected_source, SCOPE),
                  "другая дата, источник или область", (model, step))
            level = Level(*(int(row[name + "_micro"]) for name in ("cash", "pending", "rights", "equity", "nav")))
            check(min(level.cash, level.pending, level.rights, level.equity) >= 0 and
                  level.nav == level.cash + level.pending + level.rights + level.equity and level.nav > 0,
                  "нарушен баланс панели", (model, date))
            levels[model].append(level)
        check(levels[model][0] == Level(100_000 * MONEY, 0, 0, 0, 100_000 * MONEY),
              "другой начальный счет", (model,))
    return dates, levels


def read_trades(raw):
    rows = index(csv_rows(raw), "model", "execution", "security_id")
    check(len(rows) == 64, "другое количество исполнений R25")
    signals = {POINTS[1]: POINTS[0], POINTS[22]: POINTS[21]}
    trades = {model: [] for model in MODELS}
    for (model, day, sid), row in sorted(rows.items()):
        check(model in MODELS and day in signals and row["signal"] == signals.get(day)
              and row["scope"] == SCOPE, "другой ключ исполнения", (model, day, sid))
        held, qty, price, fee = (int(row[name]) for name in ("held", "signed_qty", "price_cents", "commission_micro"))
        check(qty != 0 and price > 0 and min(held, held + qty, fee) >= 0,
              "некорректное исполнение", (model, day, sid))
        trades[model].append(Trade(day, sid, held, qty, price, fee))
    return trades


def units(raw, scale, key):
    value = Fraction(raw) * scale
    check(value.denominator == 1 and value > 0, "другая единица цены или права", key)
    return value.numerator


def read_january(source, dates):
    marks = index(csv_rows(source[MARKS]), "security_id")
    active = tuple(sorted(sid for (sid,), row in marks.items()
                          if (row["signal"], row["next_session"], row["active"]) == (POINTS[0], POINTS[1], "1")))
    check(len(active) == len(marks) == 16, "другой состав 16 активных выпусков")
    closes = index(csv_rows(source[CLOSES]), "date", "security_id")
    keys = {(day, sid) for day in dates for sid in active}
    check(closes.keys() == keys, "другой набор январских отметок", sorted(closes.keys() ^ keys)[:1])
    cents = {day: {} for day in dates}
    for (day, sid), row in closes.items():
        check(row["status"] == "conditional_nominal_vendor_close", "другой тип январской отметки", (day, sid))
        cents[day][sid] = units(row["close_usd"], 100, (day, sid))

    events = index(csv_rows(source[EVENTS]), "date", "security_id", "scheduled_date")
    rates = {day: {sid: 0 for sid in active} for day in dates}
    for (day, sid, _), row in events.items():
        check((day, sid) in keys, "событие вне январского состава", (day, sid))
        if day > dates[0]:
            rates[day][sid] += units(row["per_share_usd"], MONEY, (day, sid))
    return active, cents, rates


def load(root):
    source = verify(root)
    dates, levels = read_panel(source[PANEL])
    trades = read_trades(source[TRADES])
    return dates, levels, trades, read_january(source, dates[1:22])
