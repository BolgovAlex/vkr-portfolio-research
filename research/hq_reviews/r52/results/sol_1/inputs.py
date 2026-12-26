"""Подготовка только закрепленных ключей и денежных форм R52"""

import csv
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE = "a21c54b9b36397fc08d1a9ab3f009daeb8c15db3"
SCOPE = "PREFIX_R25_R33"
MODELS = ("H", "B", "M")
VARIANTS = ("OLD", "EXIT", "FULL")
MODES = ("OPEN", "BAND20")
FIRST, LAST = "2020-02-03", "2020-02-28"
CENT = 10_000
R52 = "research/hq_reviews/r52/inputs"
HANDOFF, KIT, KEYS, FORMS, ALLOCATIONS = (
    f"{R52}/{name}" for name in ("handoff.sha256", "kit.csv", "keys.csv", "forms.csv", "allocations.csv")
)
FILES = (HANDOFF, KIT, KEYS, FORMS, ALLOCATIONS)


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
    return tuple(fields), rows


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
    check(handoff == {name: hashes[name] for name in (KIT, KEYS, FORMS)}, "другая опись передачи")
    kit = index(csv_rows(raw[KIT])[1], "path")
    check(len(kit) == 3 and kit.get((ALLOCATIONS,), {}).get("sha256") == hashes[ALLOCATIONS],
          "иная опись трех источников или версии распределений")
    return raw


@dataclass(frozen=True)
class Key:
    name: str
    sid: str
    symbol: str
    price: bool
    actual: int
    low: int
    high: int
    anchor: int | None = None


@dataclass(frozen=True)
class Form:
    constant: int
    coefficients: dict[str, int]
    known: int


def read_keys(raw):
    rows = index(csv_rows(raw)[1], "key")
    keys = {}
    for (name,), row in sorted(rows.items()):
        sid, day = row["security_id"], row["date"]
        actual, low, high = (int(row[field]) for field in ("value", "low", "high"))
        check(row["scope"] == SCOPE and actual >= 0 and bool(row["symbol"]),
              "иной режим, цена или право", (name,))
        if row["unit"] == "cents":
            anchor = int(row["anchor"])
            check((name, day) == (f"P:{sid}", LAST) and anchor > 0
                  and (low, high) == ((4 * anchor + 4) // 5, 6 * anchor // 5),
                  "другая граница BAND20 или ценовой ключ", (name,))
            keys[name] = Key(name, sid, row["symbol"], True, actual, low, high, anchor)
        else:
            check(name == f"D:{sid}:{day}" and row["unit"] == "micro" and FIRST < day <= LAST
                  and not row["anchor"] and low == 0 and high == actual,
                  "другая граница или ключ права", (name,))
            keys[name] = Key(name, sid, row["symbol"], False, actual, low, high)
    prices = {key.sid: key for key in keys.values() if key.price}
    check(len(keys) == 29 and len(prices) == 22 and all(
        key.sid in prices and key.symbol == prices[key.sid].symbol for key in keys.values()
    ), "другой состав 22 цен и семи прав")
    return keys


def read_forms(raw, allocations_raw, keys):
    fields, data = csv_rows(raw)
    check(fields == ("model", "variant", "constant_micro", "known_micro", "scope", *keys),
          "иной порядок коэффициентов")
    rows = index(data, "model", "variant")
    allocations = index(csv_rows(allocations_raw)[1], "model", "variant")
    expected = {(model, variant) for model in MODELS for variant in VARIANTS}
    check(rows.keys() == allocations.keys() == expected, "другой состав девяти денежных форм")
    prices = {key.sid: key for key in keys.values() if key.price}
    forms = {}
    for case, row in rows.items():
        amounts = allocations[case]
        coefficients = {name: int(row[name]) for name in keys}
        constant, known = int(row["constant_micro"]), int(row["known_micro"])
        quantities = {}
        anchor_equity = 0
        for sid, key in prices.items():
            coefficient = coefficients[key.name]
            check(coefficient >= 0 and coefficient % CENT == 0 and key.anchor is not None,
                  "другой коэффициент цены", (*case, key.name))
            quantities[sid] = coefficient // CENT
            anchor_equity += coefficient * key.anchor
        check(all(key.price or coefficients[key.name] == quantities[key.sid] for key in keys.values()),
              "несогласованное количество права", case)
        before, fee, term = (int(amounts[name]) for name in ("before_micro", "fee_micro", "end_micro"))
        check(row["scope"] == amounts["scope"] == SCOPE and constant > 0 and known == term
              and int(amounts["equity_micro"]) == anchor_equity
              and before - fee - anchor_equity == constant
              and known - before + fee == int(amounts["gain_micro"])
              and constant + sum(coefficients[name] * key.actual for name, key in keys.items()) == known,
              "не сходится денежная форма", case)
        forms[case] = Form(constant, coefficients, known)
    return forms


def load(root):
    raw = verify(root)
    keys = read_keys(raw[KEYS])
    return keys, read_forms(raw[FORMS], raw[ALLOCATIONS], keys)
