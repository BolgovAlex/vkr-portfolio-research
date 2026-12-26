"""Закрепленные входы R46 и проверка переданных распределений."""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import csv
import io
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
INPUTS = f"{HQ}/r46/inputs"
TICKETS = f"{HQ}/r43/inputs/tickets.csv"
CONDITIONS = f"{HQ}/r44/inputs/conditions.csv"
MARK = f"{HQ}/r45/inputs/portfolios.csv"
PACKETS = f"{HQ}/r45/results/sol_1/output/packets.csv"
RIGHTS = f"{HQ}/r45/results/sol_3/output/rights.csv"
READINESS = f"{INPUTS}/readiness.csv"
DEPTH = f"{INPUTS}/depth.csv"
SLICES = f"{INPUTS}/slices.csv"
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
CASES = ("DENSE", "WALK", "LAG", "THIN", "EDGE", "BUY_ONLY", "SELL_ONLY")
MODELS = ("H", "B", "M")
LEVELS = (1, 2, 3, 4)
SCOPE = "SYNTHETIC_ONLY"
RATE = Fraction(3, 10_000)
SLICE_FIELDS = ("case", "model", "security_id", "level", "price_cents", "signed_qty", "scope")


def digest(raw):
    return sha256(raw).hexdigest()


def index(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if not all(key) or key in result:
            raise ValueError(f"{label} duplicate or empty key: {key}")
        result[key] = row
    return result


def same_keys(received, expected, label):
    if received != expected:
        raise ValueError(f"{label} keys: missing={len(expected - received)}, extra={len(received - expected)}")


def _rows(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))


def load(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    raw = {}
    for name, expected in pins.items():
        data = (root / name).read_bytes()
        if digest(data) != expected:
            raise ValueError(f"input_hash: {name}")
        raw[name] = data
    kit = {row["path"]: row["sha256"] for row in _rows(raw[f"{INPUTS}/kit.csv"])}
    handoff = {path: h for h, path in (line.split() for line in raw[f"{INPUTS}/handoff.sha256"].decode().splitlines())}
    if set(kit) != {TICKETS, CONDITIONS, MARK, PACKETS, RIGHTS} or any(
        pins[path] != expected for path, expected in (kit | handoff).items()
    ):
        raise ValueError("R46 input manifest differs")
    tables = {name: list(_rows(raw[name])) for name in (TICKETS, CONDITIONS, PACKETS, RIGHTS, READINESS, DEPTH, SLICES)}
    tables[MARK] = [row for row in _rows(raw[MARK]) if row["case"] == "MARK"]
    return tables


@dataclass(frozen=True)
class Ticket:
    held: int
    change: int
    mark: int
    limit: int | None
    required_exit: bool


@dataclass(frozen=True)
class Opening:
    model: str
    cash: Fraction
    rights: Fraction
    reserve: Fraction
    tickets: dict[str, Ticket]


def _identity(row):
    return tuple(row[field] for field in K)


def openings(tables, packets):
    key_fields = ("model", "security_id")
    known = index(tables[PACKETS], key_fields, "pinned packets")
    received = index(packets, key_fields, "packets")
    tickets = index(tables[TICKETS], key_fields, "tickets")
    same_keys(received.keys(), known.keys(), "packets")
    same_keys(tickets.keys(), known.keys(), "tickets")
    for key, row in received.items():
        if row != known[key]:
            raise ValueError(f"packet differs from the accepted decision: {key}")

    readiness = index(tables[READINESS], ("model",), "readiness")
    rights = index(tables[RIGHTS], ("model", "security_id", "origin", "planned_date"), "rights")
    conditions = index(tables[CONDITIONS], ("security_id",), "conditions")
    by_model = {model: {} for model in MODELS}
    for model, sid in sorted(received):
        row, source = received[model, sid], tickets[model, sid]
        ready = readiness[model,]
        held, change = int(row["held"]), int(row["change"])
        cents = Fraction(source["mark_usd"]) * 100
        if (
            _identity(row) != _identity(ready) or _identity(source) != _identity(ready)
            or (row["held"], row["target"], row["change"]) != (source["held"], source["target"], source["change"])
            or row["submission"] != "STOP" or cents.denominator != 1 or cents <= 0
            or min(held, held + change) < 0
        ):
            raise ValueError(f"opening ticket differs: {model} {sid}")
        limit = None
        if change:
            condition = conditions[sid,]
            limit = int(row["limit_cents"])
            if (
                limit != int(condition["limit_cents"]) or int(cents) != int(condition["mark_cents"])
                or condition["trade_side"] != ("BUY" if change > 0 else "SELL")
                or model not in condition["order_books"].split("|")
            ):
                raise ValueError(f"limit or side differs: {model} {sid}")
        by_model[model][sid] = Ticket(held, change, int(cents), limit, row["required_exit"] == "YES")

    result = {}
    for model, book in by_model.items():
        ready = readiness[model,]
        book_rights = [row for key, row in rights.items() if key[0] == model]
        cash, rights_usd, reserve = (Fraction(ready[field]) for field in ("cash_usd", "rights_usd", "reserve_usd"))
        if (
            len(book) != int(ready["rows"])
            or sum(bool(ticket.change) for ticket in book.values()) != int(ready["changes"])
            or sum(bool(ticket.held and not ticket.change) for ticket in book.values()) != int(ready["held_without_order"])
            or sum(ticket.required_exit for ticket in book.values()) != int(ready["exits"])
            or len(book_rights) != int(ready["rights"])
            or sum(Fraction(row["amount_usd"]) for row in book_rights) != rights_usd
            or any(_identity(row) != _identity(ready) or (row["actual_credit"], row["actual_available"])
                   != ("UNKNOWN", "UNKNOWN") for row in book_rights)
            or reserve != sum(Fraction(received[model, sid]["reserve_usd"]) for sid in book)
            or not 0 <= reserve <= cash
            or tuple(ready[field] for field in ("policy", "authorization", "transition", "submission", "price_reads"))
            != ("STRICT", "NOT_GRANTED", "STOP", "STOP", "0")
        ):
            raise ValueError(f"opening cash, rights or coverage differ: {model}")
        result[model] = Opening(model, cash, rights_usd, reserve, book)
    return result


@dataclass(frozen=True)
class Level:
    bid: int
    bid_qty: int
    ask: int
    ask_qty: int


def _depth(rows, securities):
    result = {}
    for row in rows:
        key = row["case"], row["security_id"], int(row["level"])
        level = Level(int(row["bid_cents"]), int(row["bid_qty"]), int(row["ask_cents"]), int(row["ask_qty"]))
        if (
            key in result or row["scope"] != SCOPE or not 0 < level.bid < level.ask
            or min(level.bid_qty, level.ask_qty) < 0
        ):
            raise ValueError(f"invalid or duplicated depth level: {key}")
        result[key] = level

    expected = {(case, sid, level) for case in CASES for sid in securities for level in LEVELS}
    same_keys(result.keys(), expected, "depth")
    for case in CASES:
        for sid in securities:
            ladder = [result[case, sid, level] for level in LEVELS]
            if any(a.bid <= b.bid or a.ask >= b.ask for a, b in zip(ladder, ladder[1:])):
                raise ValueError(f"depth prices are out of order: {case} {sid}")
    return result


@dataclass(frozen=True)
class Fill:
    signed: int
    gross: int
    price_cost: int


NO_FILL = Fill(0, 0, 0)


def _fill(order, ticket, allocations, depth):
    case, _, sid = order
    buy = ticket.change > 0
    used = gross = cost = eligible = 0
    partial_level = False
    for rank in LEVELS:
        key = (*order, rank)
        row = allocations[key]
        step = depth[case, sid, rank]
        price, capacity = (step.ask, step.ask_qty) if buy else (step.bid, step.bid_qty)
        signed = int(row["signed_qty"])
        quantity = abs(signed)
        if int(row["price_cents"]) != price:
            raise ValueError(f"slice price differs from depth: {key}")
        if quantity > capacity:
            raise ValueError(f"slice exceeds level volume: {key}")
        inside = price <= ticket.limit if buy else price >= ticket.limit
        if signed and (not inside or (signed > 0) != buy):
            raise ValueError(f"slice side or limit differs: {key}")
        if quantity and partial_level:
            raise ValueError(f"slice has a gap before an executed level: {key}")

        partial_level = partial_level or quantity < capacity
        eligible += capacity if inside else 0
        used += quantity
        gross += quantity * price
        cost += signed * (price - ticket.mark)

    if used != min(abs(ticket.change), eligible):
        raise ValueError(f"slice quantity differs from available in-limit volume: {order}")
    return Fill(used if buy else -used, gross, cost)


def distributions(rows, depths, books, conditions):
    orders = {(model, sid) for model, book in books.items() for sid, ticket in book.tickets.items() if ticket.change}
    securities = {sid for book in books.values() for sid, ticket in book.tickets.items() if ticket.held or ticket.change}
    same_keys({row["security_id"] for row in conditions}, securities, "valuation and order securities")
    depth = _depth(depths, securities)
    allocations = {}
    for candidate in rows:
        if not isinstance(candidate, dict):
            raise ValueError("slice row must be a dict")
        row = candidate.copy()
        if row.keys() != set(SLICE_FIELDS) or row["scope"] != SCOPE or any(
            not isinstance(value, str) for value in row.values()
        ):
            raise ValueError("invalid slice fields or scope")
        key = row["case"], row["model"], row["security_id"], int(row["level"])
        if key in allocations:
            raise ValueError(f"duplicate slice level: {key}")
        allocations[key] = row
    all_orders = [(case, model, sid) for case in CASES for model, sid in sorted(orders)]
    same_keys(allocations.keys(), {(*key, level) for key in all_orders for level in LEVELS}, "slices")
    return {key: _fill(key, books[key[1]].tickets[key[2]], allocations, depth) for key in all_orders}
