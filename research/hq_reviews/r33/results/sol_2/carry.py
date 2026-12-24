"""Один переход в феврале при фиксированных остатках"""

from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r30.results.sol_2.bridge import Bridge, SnapshotPin, Snapshots
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest
from research.hq_reviews.r31.results.sol_2 import rolling
from research.hq_reviews.r32.results.sol_2 import day as r32

from . import pinned
from .pinned import FIRST, LAST, SIGNAL, SLOTS


class Context:
    def __init__(self, root):
        self.pins = pinned.Pins(root)
        self.pins.modules()
        self.days = pinned.schedule(self.pins)
        self.opening = pinned.opening_receipts(self.pins)
        self.bridge = Bridge(root, mode=ledger.AFTER)
        grid = self.bridge.grid
        # Grid читает прежние закрепленные таблицы. В передаче доступен только сигнал 28.02
        self.bridge.grid = replace(grid, windows={LAST: grid.windows[LAST]}, terms={SIGNAL: grid.terms[SIGNAL]},
                                   universe={LAST: grid.universe[LAST]}, marks={LAST: grid.marks[LAST]})
        if tuple(r[0] for r in self.days) != self.bridge.bundle.catalog.sessions[SIGNAL]:
            raise ValueError("february_schedule_differs_from_calendar")


@lru_cache(maxsize=2)
def context(root):
    return Context(Path(root).resolve())


def payload(window, date, raw, expected, entry, kind, member):
    r27.require(raw is not None, window, "day_input", "missing_" + kind + "_document", "UNKNOWN", date=date)
    r27.check_digest(expected, window, kind, raw)
    r27.require(expected == entry[kind + "_sha256"], window, "day_input", kind + "_pin_not_in_manifest", date=date)
    doc = decode(raw)
    r27.require(set(doc) == {"signal", "date", member} and (doc["signal"], doc["date"]) == (window.signal, date),
                window, "day_input", kind + "_context_or_shape", date=date)
    return doc[member]


@dataclass(frozen=True)
class Prices:
    window: r27.Window
    path: str
    date: str
    marks: dict

    def quote(self, requested, security_id):
        if requested != self.date:
            raise ValueError("quote_date_outside_current_session")
        value = self.marks.get(security_id)
        return dict(path=self.path, model=self.window.model, signal=self.window.signal, date=self.date,
                    security_id=security_id, status="OK" if value is not None else "UNKNOWN", value_usd=value,
                    source_status="CONDITIONAL" if value is not None else "UNKNOWN",
                    reason="" if value is not None else "held_security_price_missing")


def prices(window, path, date, raw, expected, entry):
    marks = payload(window, date, raw, expected, entry, "prices", "marks")
    r27.require(isinstance(marks, dict) and len(marks) == int(entry["prices"]),
                window, "valuation", "price_keys_or_count", date=date)
    values = {}
    for sid, value in marks.items():
        try:
            price = ledger.money(value) if isinstance(value, str) else None
        except (ValueError, ZeroDivisionError):
            price = None
        r27.require(sid and price is not None and price > 0, window, "valuation", "invalid_price",
                    date=date, security_id=sid)
        values[sid] = price
    return Prices(window, path, date, values)


def source_terms(bridge, slot, window, date, raw, expected, provider, entry):
    events = payload(window, date, raw, expected, entry, "source", "events")
    r27.require(isinstance(events, list) and len(events) == int(entry["source_records"]),
                window, "source_day", "source_event_count", date=date)
    old_key = None
    for item in events:
        r27.require(isinstance(item, dict) and all(isinstance(item.get(k), str) for k in r32.SOURCE_FIELDS),
                    window, "source_day", "source_event_shape", date=date)
        sid, kind = key = item["security_id"], item["event_type"]
        r27.require((item["signal"], item["date"]) == (window.signal, date) and sid and kind and
                    (old_key is None or old_key < key), window, "source_day", "source_event_key_or_order",
                    date=date, security_id=sid, type=kind)
        old_key = key
    terms, _, blocked = r32.from_rows(bridge, window, date, events)
    faults = [assembly.issue(window, date, "STOP", "accrual", "source_stop_before_quantity",
                            security_id=sid, type=kind, origin=date, source_status="STOP") for sid, kind in blocked]
    try:
        reply = provider(dict(slot), date, raw, expected)
    except Exception as error:
        reason = getattr(error, "reason", "provider_refused")
        faults.append(assembly.issue(window, date, "STOP", "provider", reason))
        return None, faults
    reply = dict(reply) if isinstance(reply, dict) else reply
    faults.extend(r32.response_issues(window, date, reply, terms, blocked))
    return (None if faults else reply["terms"]), faults


def advance(root, slot, date, snapshots, prior, *, source_day, source_sha256, prices_day, prices_sha256, provider):
    """Вернуть пару и вход следующего сигнала либо оставить последний годный снимок"""
    key = {k: slot.get(k, "") if isinstance(slot, dict) else "" for k in ("path", "model", "signal")}
    verified = False

    def stopped(issues):
        through = prior.date if verified else "UNKNOWN"
        log = tuple(row | dict(key, date=date, through=through) for row in issues)
        return rolling.RollingDay(assembly.status_of(log), through, snapshots=snapshots,
                                  pin=prior if verified else None, issues=log)

    try:
        root = Path(root).resolve()
        spec = context(root)
        bridge = spec.bridge
        ledger.require(isinstance(slot, dict) and SLOTS.get(slot.get("model")) == slot.get("slot")
                       and slot.get("path") == "nominal" and slot.get("signal") == SIGNAL,
                       "schedule", "slot_outside_fixed_holdings", date=date)
        window = r32.window_for(bridge, slot, date)
        slot = dict(slot)
        entry = spec.days.get((date,))
        r27.require(entry is not None and entry["role"] == "FIXED_HOLDINGS",
                    window, "schedule", "date_outside_fixed_holdings", date=date)
        r27.require(isinstance(prior, SnapshotPin), window, "checkpoint", "missing_snapshot_pin", "UNKNOWN", date=date)
        r27.check_digest(prior.queue_sha256, window, "queue", snapshots.queue)
        test_only = decode(snapshots.queue)["scope"] == "SYNTHETIC"
        rolling.locked_open_terms(bridge, window, slot, date, snapshots, prior, test_only=test_only, synthetic=False)
        if prior.date == FIRST and not test_only:
            origin = spec.opening[slot["model"],]
            r27.require((prior.account_sha256, prior.queue_sha256) ==
                        (origin["account_sha256"], origin["queue_sha256"]),
                        window, "checkpoint", "opening_pair_not_published", date=date)
        verified = True
        panel = prices(window, slot["path"], date, prices_day, prices_sha256, entry)
        terms, faults = source_terms(bridge, slot, window, date, source_day, source_sha256, provider, entry)
        if faults:
            return stopped(faults)
        result = rolling.advance_day(bridge, slot, date, snapshots, prior, source_terms=terms,
                                     source_sha256=digest(terms), quote=panel.quote, test_only=test_only)
        if not result.committed:
            return replace(result, through=prior.date, snapshots=snapshots, pin=prior, handoff=None)
        account, pin = result.snapshots, result.pin
        r27.require(result.status == "PASS" and result.through == date and not result.outcomes and
                    (result.handoff is not None) == (date == LAST) and isinstance(account, Snapshots) and
                    isinstance(pin, SnapshotPin) and
                    (pin.path, pin.model, pin.signal, pin.slot, pin.date) ==
                    (slot["path"], slot["model"], slot["signal"], slot["slot"], date) and
                    pin.account_sha256 == digest(account.account) != prior.account_sha256 and
                    pin.queue_sha256 == digest(account.queue) != prior.queue_sha256 and
                    decode(account.account)["positions"] == decode(snapshots.account)["positions"],
                    window, "checkpoint", "incomplete_or_changed_holdings_pair", date=date)
        return result
    except ledger.LedgerError as error:
        return stopped((error.issue,))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ZeroDivisionError) as error:
        return stopped((dict(status="STOP", action="day_input", reason=getattr(error, "reason", "invalid_day_input")),))
