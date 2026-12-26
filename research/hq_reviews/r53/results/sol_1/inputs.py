"""Подготовка только закрепленных таблиц и трех JSON R53"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from math import isfinite
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "da81ed8664120de9f526e0b257d3557efb3823b6"
SCOPE = "PREFIX_R25_R33"
SIGNAL, FIRST, JAN, LAST = "2019-12-31", "2020-01-02", "2020-01-31", "2020-02-03"
MODELS = ("H", "B", "M")
FORECASTS = {"HIST": "history", "ML": "boosted_market"}
ROUNDINGS = ("once", "separate")
CENT = 10_000
USD = 1_000_000
N = 60
HQ = "research/hq_reviews"
R53 = f"{HQ}/r53/inputs"
HANDOFF, KIT, ASSETS, PORTFOLIO = (
    f"{R53}/{name}" for name in ("handoff.sha256", "kit.csv", "assets.csv", "portfolio.csv")
)
FORECAST = f"{HQ}/r21/market/{SIGNAL}/forecast.json"
MATRICES = {name: f"{HQ}/r21/results/astra/cases/{label}_{SIGNAL}/matrices.json"
            for name, label in (("HIST", "H"), ("ML", "B"))}
FILES = (HANDOFF, KIT, ASSETS, PORTFOLIO, FORECAST, *MATRICES.values())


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
    check(handoff == {name: hashes[name] for name in (KIT, ASSETS, PORTFOLIO)}, "другая опись передачи")
    sources = index(csv_rows(raw[KIT]), "path")
    check(len(sources) == 10, "другой состав описи штаба")
    for name in (FORECAST, *MATRICES.values()):
        check(sources.get((name,), {}).get("sha256") == hashes[name], "другая версия сценарного входа", (name,))
    return raw


@dataclass(frozen=True)
class Asset:
    sid: str
    symbol: str
    entry_cents: int
    jan_cents: int
    end_cents: int
    ex: str | None
    right: int

    def return_at(self, day):
        cents = self.jan_cents if day == JAN else self.end_cents
        accrued = self.right if self.ex and FIRST < self.ex <= day else 0
        return Fraction((cents - self.entry_cents) * CENT + accrued, self.entry_cents * CENT)


@dataclass(frozen=True)
class Book:
    exposures: tuple[int, ...]
    fees: tuple[int, ...]


def read_assets(raw, ids):
    rows = index(csv_rows(raw), "security_id")
    check(len(ids) == len(rows) == 16 and len(set(ids)) == 16 and rows.keys() == {(sid,) for sid in ids},
          "другой список 16 выпусков")
    assets = []
    for i, sid in enumerate(ids):
        row = rows[sid,]
        check((row["index0"], row["scope"]) == (str(i), SCOPE), "иной индекс выпуска или область", (i, sid))
        entry, jan, end = (int(row[name]) for name in ("entry_cents", "jan_cents", "end_cents"))
        ex = row["ex"] or None
        if ex:
            right = int(row["amount_micro"])
            check(FIRST <= ex <= LAST and right > 0, "другая запись права", (sid, ex))
        else:
            check(not row["amount_micro"] and not row["scheduled"], "сумма права без даты возникновения", (sid,))
            right = 0
        check(min(entry, jan, end) > 0 and bool(row["symbol"]), "отсутствует обязательная отметка", (sid,), "UNKNOWN")
        assets.append(Asset(sid, row["symbol"], entry, jan, end, ex, right))
    check(sum(asset.ex is not None for asset in assets) == 5, "другой набор пяти календарных записей")
    return tuple(assets)


def read_books(raw, assets):
    rows = index(csv_rows(raw), "model", "security_id")
    check(rows.keys() == {(model, asset.sid) for model in MODELS for asset in assets},
          "другой набор фиксированных портфелей")
    books = {}
    for model in MODELS:
        exposures, fees = [], []
        for i, asset in enumerate(assets):
            row = rows[model, asset.sid]
            shares, fee = int(row["shares"]), int(row["fee_micro"])
            check((row["index0"], row["scope"]) == (str(i), SCOPE) and min(shares, fee) >= 0
                  and (shares > 0 or fee == 0),
                  "другая строка исходного исполнения", (model, asset.sid))
            exposures.append(shares * asset.entry_cents * CENT)
            fees.append(fee)
        check(sum(exposures) + sum(fees) <= 100_000 * USD, "первый пакет выше стартовой суммы", (model,))
        books[model] = Book(tuple(exposures), tuple(fees))
    books["I"] = Book((5000 * USD,) * len(assets), (0,) * len(assets))
    return books


def exact_row(values, length, key):
    check(isinstance(values, list) and len(values) == length and
          all(type(number) in (float, int) and isfinite(number) for number in values),
          "неполная строка binary64", key, "UNKNOWN")
    return tuple(Fraction.from_float(float(number)) for number in values)


def read_forecasts(source, ids):
    forecasts = source["forecasts"]
    check(source["signal"] == SIGNAL and source["weight"] == "1/60"
          and forecasts.keys() == set(FORECASTS.values()), "иной сигнал или модель прогноза")
    result = {}
    for forecast, name in FORECASTS.items():
        rows = forecasts[name]
        check(len(rows) == len(ids), "другой порядок прогноза", (forecast,))
        result[forecast] = tuple(exact_row(row, 3, (forecast, sid)) for sid, row in zip(ids, rows, strict=True))
    return result


def read_scenarios(raw, ids):
    result = {}
    for name, path in MATRICES.items():
        matrix = json.loads(raw[path])
        check(matrix.keys() == set(ROUNDINGS), "другая версия округления", (name,))
        for rounding in ROUNDINGS:
            rows = matrix[rounding]["rows"]
            check(len(rows) == N, "другой размер матрицы", (name, rounding), "UNKNOWN")
            result[name, rounding] = tuple(exact_row(row, len(ids), (name, rounding, t)) for t, row in enumerate(rows))
    return result


def load(root):
    raw = verify(root)
    forecast = json.loads(raw[FORECAST])
    ids = tuple(forecast["ids"])
    assets = read_assets(raw[ASSETS], ids)
    return assets, read_books(raw[PORTFOLIO], assets), read_scenarios(raw, ids), read_forecasts(forecast, ids)
