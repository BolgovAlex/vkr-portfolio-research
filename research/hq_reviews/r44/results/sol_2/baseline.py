"""Закрепленные состояния для строгой проверки и тестового учета R44."""

from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path

from research.hq_reviews.r26.results.sol_2 import month_ledger as money
from research.hq_reviews.r34.results.sol_2 import inputs
from research.hq_reviews.r41.results.sol_2 import run as r41


HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
PREFLIGHT = f"{HQ}/r44/inputs/preflight.csv"
TICKETS = f"{HQ}/r43/inputs/tickets.csv"
QUOTE_TERMS = f"{HQ}/r43/results/sol_4/output/prices.csv"
CONDITIONS = f"{HQ}/r44/inputs/conditions.csv"
SYNTHETIC = f"{HQ}/r44/inputs/synthetic.csv"
NAV_BEFORE = f"{HQ}/r34/inputs/next.csv"
QUEUE = f"{HQ}/r42/results/sol_3/output/queue.csv"
BALANCES = f"{HQ}/r42/results/sol_2/output/balances.csv"
METADATA = (
    f"{HQ}/r44/inputs/handoff.sha256", f"{HQ}/r44/inputs/kit.csv",
    f"{HQ}/r26/results/sol_2/month_ledger.py", f"{HQ}/r34/results/sol_2/inputs.py",
    f"{HQ}/r41/results/sol_2/run.py",
)

K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
RIGHT_KEY = ("security_id", "origin", "planned_date")
VERSIONS = ("account_sha256", "queue_sha256")
CASH_CHANGES = ("credit_close_usd", "available_today_usd", "available_next_usd")
CASES = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
SCOPE = "SYNTHETIC_ONLY"


def select(row, fields):
    return {field: row[field] for field in fields}


class PinnedInputs:
    def __init__(self, root):
        self.root = root
        self.hashes = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]

    def read(self, path):
        raw = (self.root / path).read_bytes()
        if inputs.digest(raw) != self.hashes[path]:
            raise ValueError(f"input_hash: {path}")
        return raw

    def rows(self, path):
        return inputs.csv_rows(self.read(path))


@dataclass(frozen=True)
class Gate:
    preflight: dict
    queue: dict
    balances: dict


def authority(files):
    preflight = r41._index(files.rows(PREFLIGHT), ("model",), "R44 preflight")
    queue = r41._index(files.rows(QUEUE), ("model", "mode", *RIGHT_KEY), "R42 queue")
    balances = r41._index(files.rows(BALANCES), ("model", "mode"), "R42 balances")
    if preflight.keys() != {(model,) for model in r41.MODELS} or balances.keys() != set(r41.KEYS):
        raise ValueError("incomplete book boundaries")
    groups = {pair: {} for pair in r41.KEYS}
    for (model, mode, *right), row in queue.items():
        key = model, mode
        if key not in groups or select(row, VERSIONS) != select(preflight[model,], VERSIONS):
            raise ValueError(f"queue version differs: {key}")
        groups[key][tuple(right)] = row

    for model in r41.MODELS:
        book = preflight[model,]
        rights = groups[model, "STRICT"]
        before = balances[model, "STRICT"]
        blocked = [row for row in rights.values() if row["action"] == "STOP"]
        if (
            book["signal"] != inputs.SIGNAL
            or (book["transition"], book["submission"], book["price_reads"]) != ("STOP", "STOP", "0")
            or len(blocked) != int(book["blocking_rights"]) or len(blocked) != 1
            or len(rights) != int(book["open_rights"]) or len(rights) != int(before["rights_before_count"])
            or sum(r41._amount(row["amount_usd"]) for row in rights.values())
            != r41._amount(before["rights_before_usd"])
            or (before["status"], before["submission"], before["rights_after_usd"])
            != ("STOP", "STOP", r41.UNKNOWN)
        ):
            raise ValueError(f"STRICT boundary differs: {model}")
    return Gate(preflight, groups, balances)


@dataclass(frozen=True)
class Ticket:
    held: int
    change: int
    mark: Fraction
    limit: Fraction | None


@dataclass(frozen=True)
class Opening:
    identity: dict
    cash: Fraction
    reserve: Fraction
    unused: Fraction
    rights: Fraction
    nav: Fraction
    tickets: dict[str, Ticket]


def _ticket(row, term):
    held, change = int(row["held"]), int(row["change"])
    mark = r41._amount(row["mark_usd"]) if held or change else Fraction(0)
    if held < 0 or held + change < 0 or ((held or change) and mark <= 0):
        raise ValueError(f"ticket quantity or mark: {row['model']} {row['security_id']}")
    limit = None
    if change:
        limit = r41._amount(term["limit_usd"])
        if (
            select(row, K) != select(term, K)
            or (term["trade_side"], int(term["quantity"]))
            != ("BUY" if change > 0 else "SELL", abs(change))
            or r41._amount(term["mark_usd"]) != mark or limit <= 0
            or (term["actual_depth"], term["actual_execution"]) != (r41.UNKNOWN, r41.UNKNOWN)
        ):
            raise ValueError(f"price terms differ: {row['model']} {row['security_id']}")
    return Ticket(held, change, mark, limit)


def _opening(files, gate, model, valuation, tickets):
    boundary = gate.preflight[model,]
    before = gate.balances[model, "STRICT"]
    raw = files.read(f"{HQ}/r34/inputs/{model}.account.json")
    account = json.loads(raw)
    internal_hash = money.payload_hash({key: value for key, value in account.items() if key != "sha256"})
    if (
        select(boundary, ("signal", *VERSIONS)) != select(valuation, ("signal", *VERSIONS))
        or boundary["account_sha256"] != inputs.digest(raw)
        or internal_hash != account["sha256"] or internal_hash != valuation["snapshot_sha256"]
        or (account["model"], account["as_of"]) != (model, boundary["signal"])
        or valuation["authorization"] != "NOT_GRANTED" or not account["complete"] or account["queue"]
    ):
        raise ValueError(f"opening version or sales queue differs: {model}")

    holdings = {key: ticket.held for key, ticket in tickets.items() if ticket.held}
    rights = {
        (row["security_id"], row["origin"], row["planned"]): money.money(row["amount"])
        for row in account["rights"]
    }
    recorded = {key: r41._amount(row["amount_usd"]) for key, row in gate.queue[model, "STRICT"].items()}
    cash, rights_total = money.money(account["cash"]), sum(rights.values(), Fraction(0))
    reserve = r41._amount(boundary["reserve_usd"])
    unused = r41._amount(boundary["unused_usd"])
    nav = r41._amount(valuation["nav_usd"])
    expected_reserve = sum(
        ticket.change * ticket.limit * (1 + money.RATE)
        for ticket in tickets.values() if ticket.change > 0
    )
    if (
        holdings != dict(account["positions"]) or rights != recorded
        or cash != r41._amount(before["cash_before_usd"])
        or reserve != expected_reserve or reserve != r41._amount(before["reserve_usd"])
        or unused != cash - reserve or unused < 0 or unused != r41._amount(before["unused_usd"])
        or nav != cash + rights_total + sum(ticket.held * ticket.mark for ticket in tickets.values())
    ):
        raise ValueError(f"opening balance differs: {model}")
    return Opening(select(boundary, K), cash, reserve, unused, rights_total, nav, tickets)


def openings(files, gate):
    for path in METADATA:
        files.read(path)
    price_terms = r41._index(files.rows(QUOTE_TERMS), ("model", "security_id"), "R43 terms")
    recorded = r41._index(files.rows(TICKETS), ("model", "security_id"), "R43 tickets")
    valuations = r41._index(files.rows(NAV_BEFORE), ("model",), "R34 NAV")
    if price_terms.keys() != {key for key, row in recorded.items() if int(row["change"])}:
        raise ValueError("price terms do not cover the decision")
    by_book = {model: {} for model in r41.MODELS}
    for (model, security_id), row in recorded.items():
        if select(row, K) != select(gate.preflight[model,], K) or row["submission"] != "STOP":
            raise ValueError(f"ticket version differs: {model} {security_id}")
        by_book[model][security_id] = _ticket(row, price_terms.get((model, security_id)))
    result = {}
    for model, tickets in by_book.items():
        boundary = gate.preflight[model,]
        if (
            len(tickets) != int(boundary["rows"])
            or sum(bool(ticket.change) for ticket in tickets.values()) != int(boundary["nonzero"])
        ):
            raise ValueError(f"ticket counts differ: {model}")
        result[model] = _opening(files, gate, model, valuations[model,], tickets)
    return result


def synthetic_prices(files, books):
    required = {sid for book in books.values() for sid, ticket in book.tickets.items() if ticket.held or ticket.change}
    conditions = r41._index(files.rows(CONDITIONS), ("security_id",), "R44 conditions")
    rows = r41._index(files.rows(SYNTHETIC), ("case", "security_id"), "R44 synthetic")
    if conditions.keys() != {(sid,) for sid in required} or rows.keys() != {
        (case, sid) for case in CASES for sid in required
    }:
        raise ValueError("incomplete synthetic prices")
    result = {}
    for key, row in rows.items():
        cents = int(row["close_cents"])
        if row["scope"] != SCOPE or cents <= 0:
            raise ValueError(f"invalid synthetic price: {key}")
        result[key] = cents
    if any(result["MARK", sid] != int(conditions[sid,]["mark_cents"]) for sid in required):
        raise ValueError("synthetic MARK differs from the accepted marks")
    return result
