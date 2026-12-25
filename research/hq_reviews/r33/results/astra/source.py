"""Проверка описи и текущих документов R33 без движения дневного счета"""
import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
INPUTS = HQ / "r33/inputs"
PIN = "42e22795ec04752f94521bfa56f3769cb4dae60d51e1de61a5f2798b7aba753a"
MODELS = "HBM"


class Halt(ValueError):
    def __init__(self, reason, status="STOP"):
        self.status, self.reason = status, reason
        self.last_confirmed = None
        super().__init__(reason)


def check(ok, reason, status="STOP"):
    if not ok:
        raise Halt(reason, status)


def digest(raw):
    return sha256(raw).hexdigest()


def read(path, pin):
    check(not path.is_symlink(), "symlink "+path.name)
    check(path.is_file(), "missing "+path.name, "UNKNOWN")
    raw = path.read_bytes()
    check(digest(raw) == pin, "SHA-256 "+path.name)
    return raw


SPEC = json.loads(read(Path(__file__).with_name("inputs.json"), PIN))


def pinned(rel):
    return read(ROOT / rel, SPEC["sha256"][str(rel)])


def rows(rel):
    return list(csv.DictReader(io.StringIO(pinned(rel).decode()), strict=True))


def audit():
    declared = {}
    for line in pinned(INPUTS / "handoff.sha256").decode().splitlines():
        pin, name = line.split()
        check(name not in declared, "duplicate handoff")
        declared[name] = pin
    for kit in (INPUTS / "kit.csv", HQ / "r32/inputs/kit.csv"):
        for row in rows(kit):
            name, pin = row["path"], row["sha256"]
            if name in SPEC["sha256"]:
                check(declared.setdefault(name, pin) == pin, "kit conflict "+name)
    versions = json.loads(pinned(HQ / "r33/inputs.json"))["roles"]
    for role, expected in SPEC["roles"].items():
        check(versions[role] == expected, "R32 "+role)
    for name, pin in SPEC["sha256"].items():
        if name.startswith(str(INPUTS)+"/") and not name.endswith("/handoff.sha256"):
            check(name in declared, "unlisted input "+name)
        check(declared.get(name, pin) == pin, "wrong handoff "+name)
        pinned(name)


sys.path.insert(0, str(ROOT))
for name in SPEC["sha256"]:
    if name.endswith(".py"):
        pinned(name)

from research.hq_reviews.r33 import february
from research.hq_reviews.r32.results.terra_b import terms
from research.hq_reviews.r32.results.sol_2 import day
from research.hq_reviews.r30.results.sol_2 import rights
from research.hq_reviews.r27.results.terra_b import window as gate
from research.hq_reviews.r27.results.sol_2.window import Window
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

JAN, FIRST, LAST = february.JAN, february.FIRST, february.LAST
MONEY = ledger.money
BRIDGE = SimpleNamespace(bundle=SimpleNamespace(window=gate))


@dataclass(frozen=True)
class Opening:
    account: ledger.State
    window: Window
    nav: Fraction


def schedule():
    dates = [r for r in rows(INPUTS / "february.csv") if r["signal"] == JAN]
    calendar = [r["date"] for r in rows(HQ / "r25/inputs/sessions.csv") if r["signal"] == JAN]
    check([r["date"] for r in dates] == calendar == sorted(set(calendar)) and len(calendar) == 19
          and calendar[0] == FIRST and calendar[-1] == LAST, "session calendar")
    for i, row in enumerate(dates):
        check(row["role"] == ("FIXED_HOLDINGS" if i else "OPENING_ONLY")
              and row["prices"] == "22" and row["authorization"] == "NOT_GRANTED", "date scope")
    mapping = [r for r in rows(HQ / "r25/results/sol_1/output/marks.csv") if r["signal"] == JAN]
    symbols = {r["security_id"]:r["source_symbol"] for r in mapping}
    check(len(mapping) == len(symbols) == 22 and all(symbols.values()), "security labels")
    return dates, symbols


def opening(model, dates):
    pair, pin = february.load(model)
    balance, = [r for r in rows(INPUTS / "balances.csv") if r["model"] == model and r["signal"] == JAN]
    slot, = [r for r in rows(HQ / "r29/inputs/slots.csv") if r["slot"] == pin.slot]
    check(slot["model"] == model and slot["path"] == pin.path == "nominal" and slot["signal"] == JAN
          and slot["execution"] == FIRST and slot["end"] == LAST and slot["authorization"] == "NOT_GRANTED"
          and balance["scope"] == "FIXED_PACKET", "fixed opening")
    rule, = [r for r in rows(HQ / "r27/inputs/settlement.csv") if r["signal"] == JAN]
    sale = ledger.Settlement(rule["t_plus_2"], rule["first_on_or_after"], rule["strictly_after"])
    calendar = ledger.Calendar(tuple(r["date"] for r in dates), {FIRST:sale})
    check(rule["execution"] == FIRST and rule["boundary"] == LAST
          and calendar.next_open(sale.due) == sale.after, "first open strictly after")
    window = Window(model, JAN, FIRST, LAST, rule["boundary_type"], ledger.AFTER)
    state = ledger.restore(json.loads(pair.account), calendar)
    queue = json.loads(pair.queue)
    history = queue["ledger_state"]
    check(state.model == queue["model"] == model and state.as_of == history["last_closed_date"] == FIRST
          and state.mode == ledger.AFTER and queue["scope"] == "ARCHIVE" and not history["active_date"],
          "opening scope")
    check(queue["queue_complete"] is True and history["rights_complete"] is True, "incomplete queue", "UNKNOWN")
    anchors = {}
    for row in history["rights"]:
        key = model, row["security_id"], row["origin"]
        source = dict(row["source_signature"])
        check(key not in anchors and row["model"] == model and row["status"] in ("OPEN", "PAID_CONDITIONAL")
              and row["actual_credit"] == row["cash_available"] == "UNKNOWN", "queue evidence")
        anchors[key] = source["scheduled_date"], MONEY(source["per_share_usd"])
    rights.compare(window, state, queue, anchors)
    check(len(state.rights) == int(balance["rights"]), "opening rights")
    return Opening(state, window, MONEY(balance["nav_usd"]))


def current(row, document, symbols):
    date, raw, prices = document
    check(date == row["date"], "session order")
    for data, key in ((raw, "source"), (prices, "prices")):
        check(data is not None, "missing "+key, "UNKNOWN")
        check(type(data) is bytes and digest(data) == row[key+"_sha256"], key+" SHA-256")
    src, quotes = terms._read_document(raw), json.loads(prices)
    check(set(quotes) == {"signal", "date", "marks"} and february.encode(quotes) == prices
          and quotes["date"] == src["date"] == date and quotes["signal"] == src["signal"] == JAN,
          "document binding")
    marks = quotes["marks"]
    check(type(marks) is dict and symbols.keys() <= marks.keys(), "missing price", "UNKNOWN")
    check(marks.keys() == symbols.keys() and len(marks) == int(row["prices"]), "price keys")
    check(all(v not in ("", None, "UNKNOWN") for v in marks.values()), "unknown price", "UNKNOWN")
    check(all(type(v) is str and MONEY(v) > 0 for v in marks.values()), "invalid price")
    events = src["events"]
    check(type(events) is list and len(events) == int(row["source_records"]), "event count")
    check(date != FIRST or not events, "opening is already closed")
    for event in events:
        check(event.keys() == terms.EVENT_FIELDS and all(type(v) is str for v in event.values())
              and event["signal"] == JAN and event["date"] == date and event["security_id"] in symbols,
              "event binding")
        gate.base_gate(event)
        check(event["scheduled_date"] not in ("", "UNKNOWN") and event["cash_per_share_usd"] not in ("", "UNKNOWN"),
              "unknown terms", "UNKNOWN")
        check(event["source_status"] == "cash_amount_and_payable_supported"
              and terms._amount(event["cash_per_share_usd"]) == terms._amount(event["source_cash_usd"])
              and event["actual_payment"] == event["cash_available"] == "UNKNOWN", "source terms")
    return {sid:MONEY(v) for sid,v in marks.items()}, events


def claims(book, date, events):
    # Берем проверку строк R32, внешняя опись текущего дня предоставлена R33
    raw, n, blocked = day.from_rows(BRIDGE, book.window, date, events)
    check(not blocked and n == len(events), "source STOP")
    shares = dict(book.account.positions)
    return tuple(ledger.Right(t["security_id"], date, t["planned"],
                              shares.get(t["security_id"], 0)*MONEY(t["per_share"]))
                 for t in json.loads(raw)["terms"])
