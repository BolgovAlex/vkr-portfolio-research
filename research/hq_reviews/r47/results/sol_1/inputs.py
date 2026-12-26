"""Подготовка фиксированных денежных сумм из пакета R21"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "c43a7bb2a0790ec221c22d443e18e4543a99e100"
HQ = "research/hq_reviews"
R47 = f"{HQ}/r47/inputs"
FRAMES = f"{R47}/frames.csv"
KIT = f"{R47}/kit.csv"
HANDOFF = f"{R47}/handoff.sha256"
ORDERS = f"{HQ}/r20/prefix/archive_orders.csv"
FILLS = f"{HQ}/r21/results/terra_a/fills.csv"
EVENTS = f"{HQ}/r21/all_events.csv"
PRIOR = (ORDERS, FILLS, EVENTS)
SCHEMAS = (f"{HQ}/r21/results/sol_2/output/expected_daily.csv", f"{HQ}/r21/market/2020-01-31/events.csv")
MODELS = ("H", "B", "M")
KEY = ("model", "signal", "execution", "security_id")
SCOPE = "ARCHIVE_R21"
FEE = Fraction(3, 10_000)


@dataclass(frozen=True)
class Window:
    dates: tuple[str, ...]
    signal1: str
    execution1: str
    signal2: str
    execution2: str
    scope: str


@dataclass(frozen=True)
class Sources:
    r1: Fraction
    r2: Fraction
    debit1: Fraction
    debit2: Fraction
    sale2: Fraction
    available_before_signal_close: Fraction
    credit_on_signal_close: Fraction
    credit_on_second_execution_close: Fraction

    @property
    def available(self):
        return self.available_before_signal_close + self.credit_on_signal_close


def expect(ok, message, key=()):
    if not ok:
        raise ValueError(f"{message} {' '.join(map(str, key))}".rstrip())


def csv_rows(raw, fields=None):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    names = tuple(reader.fieldnames or ())
    expect(names and len(set(names)) == len(names) and all(names), "неверный заголовок CSV")
    expect(fields is None or names == tuple(fields), "другая схема CSV")
    records = list(reader)
    expect(all(None not in row and None not in row.values() for row in records), "неполная или лишняя колонка")
    return records


def csv_bytes(records, fields):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode("utf-8")


def index(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        expect(key not in result, "повтор ключа", key)
        result[key] = row
    return result


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    expect(manifest["revision"] == BASE and set(hashes) == {*PRIOR, FRAMES, KIT, HANDOFF} and
           set(manifest["schema_sha256"]) == set(SCHEMAS), "STOP другая ревизия или состав описи Sol 1")
    raw = {}
    for name in hashes:
        path = root / name
        if not path.is_file():
            raise FileNotFoundError(f"UNKNOWN отсутствует закрепленный вход {name}")
        expect(path.resolve() == path, "STOP закрепленный вход заменен ссылкой", (name,))
        data = path.read_bytes()
        expect(sha256(data).hexdigest() == hashes[name], "STOP отличается SHA-256", (name,))
        raw[name] = data

    kit = index(csv_rows(raw[KIT], ("path", "sha256")), "path")
    expect(len(kit) == 15, "отличается опись 15 файлов")
    for name, digest in {**{name: hashes[name] for name in PRIOR}, **manifest["schema_sha256"]}.items():
        expect(kit.get((name,), {}).get("sha256") == digest, "отличается опись R47", (name,))
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        expect(name not in handoff, "повтор в хешах передачи", (name,))
        handoff[name] = digest
    for name in (FRAMES, KIT):
        expect(handoff.get(name) == hashes[name], "отличается хеш передачи R47", (name,))
    return raw


def read_window(raw):
    archive = index((row for row in csv_rows(raw) if row["scope"] == SCOPE), "date")
    dates = tuple(sorted(key[0] for key in archive))
    signals = sorted({row["signal"] for row in archive.values()})
    expect(len(dates) == 22 and signals == ["2019-12-31", "2020-01-31"], "другой календарь архивного среза")
    first, second = signals
    execution1 = min(row["date"] for row in archive.values() if row["signal"] == first)
    execution2 = min(row["date"] for row in archive.values() if row["signal"] == second)
    expect(execution1 == "2020-01-02" and execution2 == dates[-1] == "2020-02-03" and second in dates,
           "отличаются даты двух пакетов")
    return Window(dates, first, execution1, second, execution2, SCOPE)


def read_payments(raw, window):
    records = index(csv_rows(raw), "model", "date", "security_id", "type", "origin")
    entitlements = {}
    payments = {}
    for (model, day, sid, kind, origin), record in records.items():
        key = model, sid, origin
        amount = Fraction(record["amount_usd"])
        expect(model in MODELS and day in window.dates and origin in window.dates and day >= origin and amount >= 0,
               "событие за границей архива или ошибочная сумма", (*key, day))
        if kind == "dividend_entitlement":
            expect(day == origin, "отличается дата исходного права", key)
            entitlements[key] = amount
        elif kind == "dividend_payment":
            expect(key not in payments, "повтор платежа", key)
            payments[key] = day, amount
        else:
            raise ValueError(f"Неизвестный вид события {kind}")
    expect(all(entitlements.get(key) == value for key, (_, value) in payments.items()),
           "сохраненная выплата не согласована с начислением")
    reached = {(sid, origin, day) for (_, sid, origin), (day, _) in payments.items()}
    expect(len(reached) == 3 and payments.keys() == {(model, sid, origin) for model in MODELS
                                                     for sid, origin, _ in reached},
           "UNKNOWN отличается состав трех достигнутых сроков")
    return payments


def read_sources(raw, window):
    orders = index(csv_rows(raw[ORDERS]), *KEY)
    fills = index(csv_rows(raw[FILLS]), *KEY)
    expect(len(orders) == 67 and orders.keys() == fills.keys(), "UNKNOWN отличаются ключи 67 заявок и исполнений")
    expect({key[0] for key in orders} == set(MODELS), "отличается состав книг")

    payments = read_payments(raw[EVENTS], window)
    result = {}
    for model in MODELS:
        r1 = r2 = debit1 = debit2 = sale2 = Fraction()
        for key, order in orders.items():
            book, signal, day, _ = key
            if book != model:
                continue
            fill = fills[key]
            qty, archived = int(order["signed_order"]), int(fill["archived_fill"])
            price, limit = Fraction(fill["fill_price_usd"]), Fraction(order["order_limit_usd"])
            held = int(order["held_at_signal"])
            expect(qty and archived == qty and min(price, limit) > 0 and held + qty >= 0,
                   "отличается объем, цена или исходный остаток", key)
            if (signal, day) == (window.signal1, window.execution1):
                expect(qty > 0 and held == 0 and price <= limit, "первый пакет должен целиком состоять из покупок", key)
                r1 += qty * limit * (1 + FEE)
                debit1 += qty * price * (1 + FEE)
            elif (signal, day) == (window.signal2, window.execution2):
                if qty > 0:
                    expect(price <= limit, "цена покупки выше лимита", key)
                    r2 += qty * limit * (1 + FEE)
                    debit2 += qty * price * (1 + FEE)
                else:
                    expect(price >= limit, "цена продажи ниже лимита", key)
                    sale2 += -qty * price * (1 - FEE)
            else:
                raise ValueError(f"Дата пакета вне архива {' '.join(key)}")
        expect(min(r1, r2) > 0 and debit1 <= r1 and debit2 <= r2, "отличается состав лимитных резервов", (model,))
        receipts = [(day, amount) for (book, _, _), (day, amount) in payments.items() if book == model]
        before, current, on_execution = (
            sum((amount for day, amount in receipts if rule(day)), Fraction())
            for rule in (lambda day: day < window.signal2, lambda day: day == window.signal2,
                         lambda day: day == window.execution2)
        )
        result[model] = Sources(r1, r2, debit1, debit2, sale2, before, current, on_execution)
    return result
