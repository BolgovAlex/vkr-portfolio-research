"""Подготовка кассы из трех закрепленных таблиц R48"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from research.hq_reviews.r48.results.sol_1.ladder import BUY_MICRO_PER_CENT, Ladder


HERE = Path(__file__).resolve().parent
BASE = "ca5ac0e56a2023ce1b0ca755718ae16f2cc1a8dc"
R48 = "research/hq_reviews/r48"
KIT = f"{R48}/inputs/kit.csv"
HANDOFF = f"{R48}/inputs/handoff.sha256"
SHOCKS = f"{R48}/inputs/shocks.csv"
BUYS = f"{R48}/inputs/buys.csv"
HEADROOM = f"{R48}/inputs/headroom.csv"
ALLOCATE = f"{R48}/allocate.py"
FILES = (KIT, HANDOFF, SHOCKS, BUYS, HEADROOM, ALLOCATE)
MODELS = ("H", "B", "M")
PAYOUTS = ("PLAN", "DELAY_ALL")
SCOPE = "FIXED_R21_SIZE"
MICRO = 1_000_000
CAPITAL = 100_000 * MICRO
BITS = 14
MASKS = 1 << BITS


@dataclass(frozen=True)
class Design:
    ladder: Ladder
    increments: tuple[int, ...]
    archive_cash: dict[str, int]

    def domain(self, payout):
        high = self.archive_cash[payout]
        return high - sum(self.increments), high

    def cash(self, payout, mask):
        return self.archive_cash[payout] - sum(delta for bit, delta in enumerate(self.increments) if mask & (1 << bit))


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


def micro(text):
    amount = Fraction(text) * MICRO
    expect(amount.denominator == 1, "ожидается точная сумма в микродолларах", (text,))
    return amount.numerator


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    expect(manifest["revision"] == BASE and set(hashes) == set(FILES), "STOP другая ревизия или состав описи Sol 1")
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
    expect(len(kit) == 8, "отличается опись восьми исходных файлов")
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        expect(name not in handoff, "повтор в хешах передачи", (name,))
        handoff[name] = digest
    for name in (KIT, SHOCKS, BUYS, HEADROOM):
        expect(handoff.get(name) == hashes[name], "отличается хеш передачи R48", (name,))
    return raw


def read_designs(raw):
    shocks = csv_rows(raw[SHOCKS], ("bit", "security_id", "archive_cents", "limit_cents",
                                   *(f"{model}_qty" for model in MODELS)))
    shocks = sorted(shocks, key=lambda row: int(row["bit"]))
    expect([int(row["bit"]) for row in shocks] == list(range(BITS)) and
           [row["security_id"] for row in shocks] == sorted({row["security_id"] for row in shocks}),
           "отличается порядок 14 битов")
    costs = [(int(row["archive_cents"]), int(row["limit_cents"])) for row in shocks]
    expect(all(0 < lo <= hi for lo, hi in costs), "неверная цена первого пакета")
    buys = index(csv_rows(raw[BUYS], ("model", "security_id", "quantity", "limit_cents")), "model", "security_id")
    heads = index(csv_rows(raw[HEADROOM]), "model", "payout")
    expect(len(buys) == 20 and {key[0] for key in buys} == set(MODELS) and
           heads.keys() == {(model, payout) for model in MODELS for payout in PAYOUTS},
           "отличается состав покупок или выплат")
    designs = {}
    total_first = 0
    for model in MODELS:
        weights = tuple(int(row[f"{model}_qty"]) for row in shocks)
        expect(min(weights) >= 0, "неверное количество первого пакета", (model,))
        total_first += sum(qty > 0 for qty in weights)
        archive = sum(qty * lo * BUY_MICRO_PER_CENT for qty, (lo, _) in zip(weights, costs, strict=True))
        increments = tuple(qty * (hi - lo) * BUY_MICRO_PER_CENT
                           for qty, (lo, hi) in zip(weights, costs, strict=True))
        total_shock = sum(increments)
        ladder = Ladder((sid, int(row["quantity"]), int(row["limit_cents"]))
                        for (book, sid), row in buys.items() if book == model)
        base_cash = {}
        for payout in PAYOUTS:
            row = heads[model, payout]
            paid = micro(row["paid_usd"])
            high = CAPITAL - archive + paid
            expect(row["scope"] == "ARCHIVE_R21" and paid >= 0 and
                   (payout == "PLAN" or paid == 0) and archive == micro(row["debit1_usd"]) and
                   total_shock == micro(row["room_to_limit_usd"]) and archive + total_shock == micro(row["reserve1_usd"]) and
                   ladder.full == micro(row["reserve2_usd"]) and high - ladder.full == micro(row["free_at_archive_usd"]) and
                   high - total_shock - ladder.full == micro(row["free_at_limit_usd"]) and high >= total_shock,
                   "касса, лимиты или выплата отличаются от опор R47", (model, payout))
            base_cash[payout] = high
        designs[model] = Design(ladder, increments, base_cash)
    expect(total_first == 30, "отличается состав 30 первых покупок")
    return designs


def mask_costs(increments):
    costs = [0] * MASKS
    for mask in range(1, MASKS):
        bit = mask & -mask
        costs[mask] = costs[mask ^ bit] + increments[bit.bit_length() - 1]
    return costs
