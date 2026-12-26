"""Подготовка позиций, уровней и прав на закрепленных входах R51"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "fa35a3658e1e9a7ab84d16b0dd1db2580ac378a9"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
CENT = 10_000
FIRST = "2020-02-03"
LAST = "2020-02-28"
DATES = (FIRST, LAST)
HQ = "research/hq_reviews"
R51 = f"{HQ}/r51/inputs"
HANDOFF, KIT, POSITIONS = (f"{R51}/{name}" for name in ("handoff.sha256", "kit.csv", "positions.csv"))
PANEL, TRADES = (f"{HQ}/r50/inputs/{name}.csv" for name in ("panel", "trades"))
RIGHTS = f"{HQ}/r33/results/terra_b/output/rights.csv"
FILES = (HANDOFF, KIT, POSITIONS, PANEL, TRADES, RIGHTS)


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
    check(manifest["revision"] == BASE and manifest["scope"] == SCOPE and hashes.keys() == set(FILES),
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
    check(handoff == {name: hashes[name] for name in (KIT, POSITIONS)}, "другая опись передачи")
    kit = index(csv_rows(raw[KIT]), "path")
    check(len(kit) == 9, "другой состав описи штаба")
    for name in (PANEL, TRADES, RIGHTS):
        check(kit.get((name,), {}).get("sha256") == hashes[name], "другой исходный файл", (name,))
    return raw


@dataclass(frozen=True)
class Position:
    sid: str
    symbol: str
    active: bool
    before: int
    change: int
    first_cents: int
    last_cents: int
    fee: int

    @property
    def after(self):
        return self.before + self.change


@dataclass(frozen=True)
class Level:
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int


def read_levels(raw):
    selected = [row for row in csv_rows(raw) if row["date"] in DATES]
    rows = index(selected, "model", "date")
    check(rows.keys() == {(model, day) for model in MODELS for day in DATES}, "неполный набор шести оценок")
    levels = {}
    for (model, day), row in rows.items():
        expected = ("R25", "22") if day == FIRST else ("R33", "40")
        check((row["source"], row["step"]) == expected and row["scope"] == SCOPE,
              "иная версия оценки", (model, day))
        value = Level(*(int(row[name + "_micro"]) for name in ("cash", "pending", "rights", "equity", "nav")))
        check(min(value.cash, value.pending, value.rights, value.equity) >= 0 and
              value.nav == value.cash + value.pending + value.rights + value.equity and value.nav > 0,
              "нарушен баланс панели", (model, day))
        levels[model, day] = value
    return levels


def read_positions(raw, trades_raw):
    rows = index(csv_rows(raw), "model", "security_id")
    roster = {sid for model, sid in rows if model == "M"}
    check(len(roster) == 22 and rows.keys() == {(model, sid) for model in MODELS for sid in roster},
          "другой ключ 66 позиций")
    active_columns = sorted(int(r["column_index0"]) for (model, _), r in rows.items()
                            if model == "M" and r["active"] == "1")
    check(active_columns == list(range(16)), "другой список 16 активных выпусков")

    trades = index(csv_rows(trades_raw), "model", "execution", "security_id")
    check(len(trades) == 64 and all(
        (model, sid) in rows and execution in ("2020-01-02", FIRST) and row["scope"] == SCOPE
        and row["signal"] == ("2019-12-31" if execution == "2020-01-02" else "2020-01-31")
        for (model, execution, sid), row in trades.items()
    ), "другой набор двух пакетов исполнений")
    positions = {model: {} for model in MODELS}
    common = ("symbol", "active", "column_index0", "mark_cents", "close_0203_cents", "close_0228_cents")
    for model, sid in sorted(rows):
        row = rows[model, sid]
        check(all(row[field] == rows["M", sid][field] for field in common)
              and row["scope"] == SCOPE and row["active"] in ("0", "1")
              and bool(row["column_index0"]) == (row["active"] == "1"),
              "отличается общая цена или активность", (model, sid))
        position = Position(sid, row["symbol"], row["active"] == "1", int(row["before"]), int(row["change"]),
                            int(row["close_0203_cents"]), int(row["close_0228_cents"]), int(row["fee_micro"]))
        check(position.after == int(row["after"]) and min(position.before, position.after, position.fee) >= 0
              and min(position.first_cents, position.last_cents) > 0
              and (position.active or (position.after == 0 and position.change <= 0)),
              "некорректный перенос или обязательный выход", (model, sid))
        opening = trades.get((model, "2020-01-02", sid))
        check(position.before == (int(opening["signed_qty"]) if opening else 0)
              and (opening is None or (opening["held"] == "0" and position.before > 0)),
              "начальный остаток расходится с первым исполнением", (model, sid))
        trade = trades.get((model, FIRST, sid))
        if trade:
            compared = (
                ("held", "before"), ("signed_qty", "change"), ("mark_cents", "mark_cents"),
                ("limit_cents", "limit_cents"), ("price_cents", "close_0203_cents"), ("commission_micro", "fee_micro"),
            )
            check(position.change and all(trade[left] == row[right] for left, right in compared),
                  "позиция расходится со вторым исполнением", (model, sid))
        else:
            check(position.change == position.fee == 0 and not row["limit_cents"],
                  "отсутствует строка второго исполнения", (model, sid), "UNKNOWN")
        positions[model][sid] = position
    return positions


def micro(raw):
    amount = Fraction(raw) * 1_000_000
    check(amount.denominator == 1 and amount >= 0, "другая единица суммы права", (raw,))
    return amount.numerator


def read_rights(raw, positions, levels):
    rows = index(csv_rows(raw), "model", "security_id", "origin")
    event_keys = {(sid, origin) for model, sid, origin in rows if model == "M"}
    check(rows.keys() == {(model, sid, origin) for model in MODELS for sid, origin in event_keys}
          and len(event_keys) == 9, "другой набор сохраненных прав")
    rates = {sid: 0 for sid in positions["M"]}
    incoming = dict.fromkeys(MODELS, 0)
    closing = dict.fromkeys(MODELS, 0)
    for (model, sid, origin), row in sorted(rows.items()):
        key = model, sid, origin
        status = row["status_at_2020_02_28"]
        check(sid in rates and origin <= LAST and row["scope"] == "ARCHIVE_MODEL_CONDITIONAL"
              and row["actual_credit"] == row["cash_available"] == "UNKNOWN"
              and status in ("OPEN", "PAID_CONDITIONAL"), "другой ключ или статус права", key)
        rate = micro(row["per_share_usd"])
        amount = micro(row["amount_usd"])
        quantity = int(row["quantity_before"])
        check(rate == micro(rows["M", sid, origin]["per_share_usd"]) and quantity >= 0 and amount == quantity * rate,
              "другая ставка или несогласованная сумма права", key)
        if origin <= FIRST:
            check(row["entry"] == "OPEN_AT_2020_02_03", "другой входящий статус права", key)
            incoming[model] += amount
        else:
            check(row["entry"] == "NEW_IN_WINDOW" and quantity == positions[model][sid].after,
                  "другое количество при новом праве", key)
            if model == "M":
                rates[sid] += rate
        if status == "OPEN":
            check(not row["paid_date"], "погашение для открытого права", key)
            closing[model] += amount
        else:
            check(FIRST < row["paid_date"] <= LAST, "погашение вне закрытого окна", key)
    for model in MODELS:
        check(incoming[model] == levels[model, FIRST].rights and closing[model] == levels[model, LAST].rights,
              "права не сходятся с панелью на границах", (model,))
    return rates


def load(root):
    raw = verify(root)
    levels = read_levels(raw[PANEL])
    positions = read_positions(raw[POSITIONS], raw[TRADES])
    return positions, levels, read_rights(raw[RIGHTS], positions, levels)
