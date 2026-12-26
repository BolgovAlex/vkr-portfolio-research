"""Опись, единицы, общие ключи и сверка девяти сохраненных форм"""

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

PIN = "0a1ef34b4ab218287d189e7443f1488967be43d447bdfdce37ed0604fd90aac1"
SCOPE = "PREFIX_R25_R33"
START, END = "2020-02-03", "2020-02-28"
BOOKS = ("H", "B", "M")
MODES = ("OPEN", "BAND20")
TARGETS = {"FIVE": ("BM", "MH", "G_H", "G_B", "G_M"), "LEAD": ("BM", "BH")}


def check(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def read(root):
    data = Path(__file__).with_name("inputs.json").read_bytes()
    check(hashlib.sha256(data).hexdigest() == PIN, "inputs.json")
    spec = json.loads(data)
    tables = {}
    for path, digest in {**spec["inputs"], **spec["kit"]}.items():
        if path.endswith(".csv"):
            raw = (root / path).read_bytes()
            check(hashlib.sha256(raw).hexdigest() == digest, path)
            tables[Path(path).stem] = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    check({r["path"]: r["sha256"] for r in tables["kit"]} == spec["kit"], "kit")
    return tables


def index(rows, *columns):
    result = {tuple(r[k] for k in columns): r for r in rows}
    check(len(result) == len(rows), columns)
    return result


@dataclass(frozen=True)
class Key:
    symbol: str
    value: int
    low: int
    high: int

    def edges(self, key, mode):
        if mode == "OPEN" and key.startswith("P:"):
            return 0, None
        return self.low, self.high


@dataclass(frozen=True)
class Form:
    constant: int
    known: int
    coeff: dict[str, int]

    def value(self, values):
        return self.constant + sum(c*values[k] for k, c in self.coeff.items())

    def __sub__(self, other):
        return Form(self.constant-other.constant, self.known-other.known,
                    {k: c-other.coeff[k] for k, c in self.coeff.items()})


def validate_keys(tables, positions):
    keys = {}
    rights = index([r for r in tables["rights"] if START < r["origin"] <= END],
                   "model", "security_id", "origin")
    for row in tables["keys"]:
        k, s, date = row["key"], row["security_id"], row["date"]
        item = Key(row["symbol"], int(row["value"]), int(row["low"]), int(row["high"]))
        check(k not in keys and item.value >= 0, k)
        for m in BOOKS:
            p = positions[m, s]
            check(item.symbol == p["symbol"], k)
            if k.startswith("P:"):
                a = int(row["anchor"])
                check(k == "P:"+s and date == END and row["unit"] == "cents" and
                      a == int(p["close_0203_cents"]) > 0 and item.value == int(p["close_0228_cents"]) and
                      (item.low, item.high) == ((4*a+4)//5, 6*a//5), k)
            else:
                r = rights[m, s, date]
                check(k == f"D:{s}:{date}" and row["unit"] == "micro" and
                      item.low == 0 and item.high == item.value == Fraction(r["per_share_usd"])*1000000
                      and r["entry"] == "NEW_IN_WINDOW" and item.symbol == r["symbol"], k)
        keys[k] = item
    check(len(keys) == 29 and len(rights) == 21 and
          sum(k.startswith("D:") for k in keys) == 7, "keys")
    return dict(sorted(keys.items()))


def prepare(tables):
    for name in ("keys", "forms", "positions", "allocations"):
        check(all(r["scope"] == SCOPE for r in tables[name]), name)
    pos = index(tables["positions"], "model", "security_id")
    forms = index(tables["forms"], "model", "variant")
    accounts = index(tables["allocations"], "model", "variant")
    check(len(pos) == 66 and len(accounts) == len(forms) == 9, "sizes")
    keys = validate_keys(tables, pos)
    values = {k: x.value for k, x in keys.items()}
    lines = {}
    for m in BOOKS:
        v = int(accounts[m, "OLD"]["before_micro"])
        for variant in ("OLD", "EXIT", "FULL"):
            a, row = accounts[m, variant], forms[m, variant]
            check(list(row)[5:] == list(keys), "columns")
            fee = equity = 0
            coeff = {}
            for k in keys:
                r = pos[m, k.split(":")[1]]
                changed = variant == "FULL" or (variant == "EXIT" and r["active"] == "0")
                n = int(r["after"] if changed else r["before"])
                if k.startswith("P:"):
                    fee += int(r["fee_micro"]) if changed else 0
                    equity += n*10000*int(r["close_0203_cents"])
                    n *= 10000
                coeff[k] = int(row[k])
                check(coeff[k] == n, (m, variant, k))
            f = Form(int(row["constant_micro"]), int(row["known_micro"]), coeff)
            check(v == int(a["before_micro"]) and fee == int(a["fee_micro"]) and
                  equity == int(a["equity_micro"]) and f.constant == v-fee-equity and
                  f.value(values) == f.known == int(a["end_micro"]) == v-fee+int(a["gain_micro"]),
                  (m, variant, "balance"))
            lines[m, variant] = f
    claims = {pair: lines[pair[0], "FULL"] - lines[pair[1], "FULL"] for pair in ("BM", "MH", "BH")}
    for m in BOOKS:
        claims["G_"+m] = lines[m, "FULL"] - lines[m, "OLD"]
    return keys, claims
