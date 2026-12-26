"""Построение размеров заявок R48 до чтения оценочных цен."""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import csv
import importlib.util
import io
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R48 = f"{HQ}/r48"
INPUTS = f"{R48}/inputs"
SHOCKS = f"{INPUTS}/shocks.csv"
BUYS = f"{INPUTS}/buys.csv"
HEADROOM = f"{INPUTS}/headroom.csv"
ALLOCATE = f"{R48}/allocate.py"
VALUATION = f"{INPUTS}/valuation.csv"
MODELS = ("H", "B", "M")
PAYOUTS = ("PLAN", "DELAY_ALL")
RULES = ("FLOOR", "REMAINDER")
SCOPE = "FIXED_R21_SIZE"
PER_USD = 1_000_000
CENT = 10_000
FEE_PER_CENT = 3
BUY_PER_CENT = CENT + FEE_PER_CENT
START = 100_000 * PER_USD
MASK_COUNT = 1 << 14


def digest(raw):
    return sha256(raw).hexdigest()


def micro(value):
    scaled = Fraction(value) * PER_USD
    if scaled.denominator != 1:
        raise ValueError(f"USD amount is not exact in microdollars: {value}")
    return int(scaled)


def index(rows, fields):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in result:
            raise ValueError(f"duplicate key: {key}")
        result[key] = row
    return result


class Inputs:
    def __init__(self, root):
        self.root = root
        self.pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
        legacy = {row["path"]: row["sha256"] for row in self.rows(f"{INPUTS}/kit.csv")}
        handoff = {
            path: h for h, path in (line.split() for line in self.read(f"{INPUTS}/handoff.sha256").decode().splitlines())
        }
        if len(legacy) != 8 or any(
            (legacy | handoff).get(path) != h for path, h in self.pins.items()
            if path not in (ALLOCATE, f"{INPUTS}/handoff.sha256")
        ):
            raise ValueError("R48 manifest differs")

    def read(self, path):
        raw = (self.root / path).read_bytes()
        if digest(raw) != self.pins[path]:
            raise ValueError(f"input_hash: {path}")
        return raw

    def rows(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode("utf-8"), newline="")))

    def allocator(self):
        self.read(ALLOCATE)
        spec = importlib.util.spec_from_file_location("r48_hq_allocate", self.root / ALLOCATE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.allocate


@dataclass(frozen=True)
class Size:
    quantities: tuple[int, ...]
    leftover: int


@dataclass(frozen=True)
class Sizing:
    securities: tuple[str, ...]
    masks: tuple[int, ...]
    orders: dict
    initial_gross: dict
    extra_cents: dict
    selected: dict


def _subset_totals(values):
    totals = [0] * MASK_COUNT
    for mask in range(1, MASK_COUNT):
        bit = mask & -mask
        totals[mask] = totals[mask ^ bit] + values[bit.bit_length() - 1]
    return totals


def sizes(source, masks=range(MASK_COUNT)):
    masks = tuple(masks)
    if len(set(masks)) != len(masks) or any(mask < 0 or mask >= MASK_COUNT for mask in masks):
        raise ValueError("mask outside the unique 14-bit grid")
    shocks = sorted(source.rows(SHOCKS), key=lambda row: row["security_id"])
    securities = tuple(row["security_id"] for row in shocks)
    if len(securities) != 14 or len(set(securities)) != 14 or any(
        int(row["bit"]) != bit for bit, row in enumerate(shocks)
    ):
        raise ValueError("invalid common shock bits")
    buy_rows = index(source.rows(BUYS), ("model", "security_id"))
    headroom = index(source.rows(HEADROOM), ("model", "payout"))
    if len(buy_rows) != 20 or {key[0] for key in buy_rows} != set(MODELS) or headroom.keys() != {
        (model, payout) for model in MODELS for payout in PAYOUTS
    }:
        raise ValueError("incomplete second purchase packet or headroom")
    allocate = source.allocator()
    orders, initial_gross, extra_cents, selected = {}, {}, {}, {}
    for model in MODELS:
        packet = tuple(
            (sid, int(row["quantity"]), int(row["limit_cents"]))
            for (book, sid), row in sorted(buy_rows.items()) if book == model
        )
        orders[model] = packet
        shock_cost = [
            (int(row["limit_cents"]) - int(row["archive_cents"])) * int(row[f"{model}_qty"])
            for row in shocks
        ]
        if min(shock_cost) < 0:
            raise ValueError(f"invalid shock direction: {model}")
        full_grid = _subset_totals(shock_cost)
        extra_cents[model] = tuple(full_grid[mask] for mask in masks)
        archive_cents = sum(int(row["archive_cents"]) * int(row[f"{model}_qty"]) for row in shocks)
        initial_gross[model] = archive_cents * CENT
        debit = archive_cents * BUY_PER_CENT
        reserve = sum(q * cents * BUY_PER_CENT for _, q, cents in packet)
        for payout in PAYOUTS:
            row = headroom[model, payout]
            free = START - debit + micro(row["paid_usd"])
            if (
                debit != micro(row["debit1_usd"])
                or reserve != micro(row["reserve2_usd"])
                or free - reserve != micro(row["free_at_archive_usd"])
                or free - reserve - full_grid[-1] * BUY_PER_CENT != micro(row["free_at_limit_usd"])
            ):
                raise ValueError(f"headroom and fixed packets differ: {model} {payout}")
            for rule in RULES:
                cases = []
                for bump in extra_cents[model]:
                    cash = free - bump * BUY_PER_CENT
                    outcome = allocate(cash, packet, rule)
                    quantities = tuple(outcome[sid] for sid, _, _ in packet)
                    spent = sum(n * cents * BUY_PER_CENT for n, (_, _, cents) in zip(quantities, packet))
                    if spent > cash or any(not 0 <= n <= q for n, (_, q, _) in zip(quantities, packet)):
                        raise ValueError(f"allocation exceeds the fixed cash or demand: {model} {payout} {rule}")
                    cases.append(Size(quantities, cash - spent))
                selected[model, payout, rule] = tuple(cases)
    return Sizing(securities, masks, orders, initial_gross, extra_cents, selected)
