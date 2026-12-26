"""Разрешенный срез R47. Денежная единица внутри расчета - миллионная USD"""

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from fractions import Fraction as F
from pathlib import Path

PIN = "dc5ee3688d31ecb8f30dd3a051029441adf29c8d784357f1d76c780a133f3b20"
MODELS = "BHM"
PAIRS = ("B-H", "B-M", "H-M")
METRICS = ("nav", "rights", "settled")
SCOPE = "ARCHIVE_R21"
UNIT = 1_000_000
START = 100_000 * UNIT


def require(condition, label):
    if not condition:
        raise ValueError(label)


def micro(value):
    scaled = F(value) * UNIT
    require(scaled.denominator == 1, value)
    return scaled.numerator


def usd(n):
    whole, part = divmod(abs(n), UNIT)
    return f"{'-' if n < 0 else ''}{whole}.{part:06d}"


def read(root):
    data = Path(__file__).with_name("inputs.json").read_bytes()
    require(hashlib.sha256(data).hexdigest() == PIN, "inputs.json")
    tables = {}
    for path, digest in json.loads(data)["inputs"].items():
        raw = (root / path).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, path)
        tables[Path(path).stem] = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    return tables


@dataclass(frozen=True)
class Funding:
    first: int
    debit: int
    second: int


@dataclass(frozen=True)
class Event:
    ex: str
    security: str
    due: str
    amounts: dict[str, int]


@dataclass(frozen=True)
class Archive:
    days: list[str]
    signal: str
    funding: dict[str, Funding]
    events: list[Event]
    daily: dict[tuple[str, str], tuple[int, ...]]


def funding(orders, fills, signals):
    def index(rows):
        result = {(r["model"], r["signal"], r["execution"], r["security_id"]): r for r in rows}
        require(len(result) == len(rows) == 67, "orders")
        return result

    requests, trades = index(orders), index(fills)
    require(requests.keys() == trades.keys(), "fill keys")
    sums = {m: [F(0), F(0), F(0)] for m in MODELS}
    for key, row in requests.items():
        m, signal, _, _ = key
        q = int(row["signed_order"])
        require(q == int(trades[key]["archived_fill"]) and q != 0, key)
        package = signals.index(signal)
        if q < 0:
            require(package == 1 and -q <= int(row["held_at_signal"]), key)
            continue
        limit = F(row["order_limit_usd"])
        price = F(trades[key]["fill_price_usd"])
        require(0 < price <= limit, key)
        sums[m][2 * package] += q * limit
        if package == 0:
            sums[m][1] += q * price
    return {m: Funding(*(micro(x * F(10003, 10000)) for x in amounts))
            for m, amounts in sums.items()}


def calendar(rows, days):
    ex, paid = {}, {}
    for r in rows:
        key = r["origin"], r["security_id"]
        m, day, value = r["model"], r["date"], micro(r["amount_usd"])
        require(day in days and day >= key[0] and value >= 0, key)
        if r["type"] == "dividend_entitlement":
            require(day == key[0] and m not in ex.setdefault(key, {}), key)
            ex[key][m] = value
        else:
            require(r["type"] == "dividend_payment" and m not in paid.setdefault(key, {}), key)
            paid[key][m] = (day, value)
    require(len(ex) == 5 and len(paid) == 3 and paid.keys() <= ex.keys(), "events")
    events = []
    for key, amounts in sorted(ex.items()):
        require(set(amounts) == set(MODELS), key)
        due = ""
        if key in paid:
            due = paid[key]["B"][0]
            require(paid[key] == {m: (due, v) for m, v in amounts.items()}, key)
        events.append(Event(key[0], key[1], due, amounts))
    return events


def prepare(tables):
    frames = [r for r in tables["frames"] if r["scope"] == SCOPE]
    days = sorted(r["date"] for r in frames)
    signals = sorted({r["signal"] for r in frames})
    require(len(days) == len(set(days)) == 22 and len(signals) == 2, "frames")
    costs = funding(tables["archive_orders"], tables["fills"], signals)
    events = calendar(tables["all_events"], days)
    daily = {(r["date"], r["book"]): tuple(micro(r[f"archive_{k}_usd"]) for k in METRICS)
             for r in tables["expected_daily"] if r["date"] in days}
    require(daily.keys() == {(d, m) for d in days for m in MODELS}, "daily")
    return Archive(days, signals[1], costs, events, daily)
