"""Штабная передача счета и локальный поставщик свидетельства TEST_ONLY"""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
import json
from math import floor
from typing import TYPE_CHECKING, TypedDict

from .own import DENIED, TEST, ZERO_BUDGET
from .sources import (
    HQ, PILOT, R29_SOL, R30_ASTRA, R30_SOL, R31, SEMANTIC_CASES, digest, encode, require, verify,
)


if TYPE_CHECKING:
    from research.hq_reviews.r26.results.sol_1.decision import DecisionInput


class TestInput(TypedDict):
    slot: dict
    account: DecisionInput
    inventory: bytes
    inventory_sha256: str
    previous: dict | None
    targets: bytes
    decision: bytes
    decision_sha256: str
    origin: bytes
    origin_sha256: str
    test_only: bool


@dataclass(frozen=True)
class AccountSample:
    slot: dict
    account: DecisionInput
    inventory: bytes
    inventory_sha256: str
    previous: dict | None

    def params(self):
        return dict(slot=self.slot, account=self.account, inventory=self.inventory,
                    inventory_sha256=self.inventory_sha256, previous=self.previous)


class Samples:
    def __init__(self, inputs):
        self.inputs = inputs
        self.api = inputs.r29
        store = inputs.module(f"{R29_SOL}/controls.py", f"{R29_SOL}/binding.py", f"{R29_SOL}/submission.py")
        self.saved = store.SavedAccounts(self.api.Sources(inputs.root))
        self.ledger = inputs.module(f"{HQ}/r26/results/sol_2/month_ledger.py")
        self.archive = {r["slot"]: r for r in self.rows(f"{R31}/inputs/chain.csv")}
        self.receipts = {r["slot"]: r for r in self.rows(f"{R30_ASTRA}/output/receipts.csv")}
        self.closes = {(r["slot"], r["date"]): r for r in self.rows(f"{HQ}/r30/results/sol_2/output/daily.csv")
                       if r["slot"] in ("1", "2", "3") and r["date"] == "2020-01-31"}
        self.packets = {r["slot"]: r for r in self.rows(f"{R30_SOL}/output/packets.csv")}
        require(len(self.archive) == len(self.receipts) == len(self.packets) == 6 and len(self.closes) == 3,
                ("samples",), "неполный короткий контроль")

    def rows(self, name, fields=None):
        return self.api.rows(self.inputs.read(name), fields)

    def account(self, slot_id):
        slot, receipt = self.inputs.schedule[slot_id], self.receipts[slot_id]
        key = slot["model"], slot["signal"]
        account, inventory = self.saved.prepare(key)
        pin = receipt["ledger_sha256"]
        verify(inventory, pin, key, "входа подтвержденного счета")
        prior = slot["previous_slot"]
        previous = None
        if prior:
            source = self.closes[prior, slot["signal"]]
            require(source["status"] == "PASS" and
                    (source["path"], source["model"], source["signal"]) ==
                    (slot["path"], slot["model"], self.inputs.schedule[prior]["signal"]) and
                    source["account_sha256"] == self.archive[prior]["account_sha256"] ==
                    self.inputs.notes["previous_account_sha256"][slot_id] and
                    source["snapshot_sha256"] == self.packets[slot_id]["previous_snapshot_sha256"] and
                    source["inventory_sha256"] == pin and source["nav_usd"] == account.state["nav_usd"],
                    key, "прежнее закрытие и переданная опись различаются")
            previous = dict(slot=self.inputs.schedule[prior], snapshot_sha256=source["snapshot_sha256"],
                            inventory_sha256=pin)
        return AccountSample(slot, account, inventory, pin, previous)

    def replay(self, sample):
        slot = sample.slot
        report = self.receipts[slot["slot"]]
        pin = self.archive[slot["slot"]]["decision_sha256"]
        evidence = f"{PILOT}/decisions/{slot['model']}_{slot['signal']}"
        document = self.inputs.read(f"{R30_ASTRA}/output/decisions/{slot['slot']}.json")
        targets = self.inputs.read(f"{evidence}/targets.csv")
        verify(document, pin, (slot["slot"],), "архивного решения")
        verify(targets, report["targets_sha256"], (slot["slot"],), "архивных целей")
        require(report["math_status"] == "PASS" and report["certificates"] == "4"
                and report["decision_sha256"] == pin, (slot["slot"],), "архивное решение не принято")
        return dict(**sample.params(), targets=targets, decision=document, decision_sha256=pin)

    def doubled(self, sample):
        account = sample.account
        state = dict(account.state, **{key: self.ledger.text(2 * Fraction(account.state[key]))
                                     for key in self.saved.intake.STATE[2:]})
        holdings = tuple(dict(r, held_shares=str(2 * int(r["held_shares"]))) for r in account.holdings)
        result = replace(account, state=state, holdings=holdings)
        files = self.saved.prior.serialize(self.saved.intake, result)
        hashes = {name: digest(raw) for name, raw in files.items()}
        hashes["forecast.json"] = sample.slot["forecast_sha256"]
        raw = self.saved.intake.encode(dict(model=sample.slot["model"], signal=sample.slot["signal"],
                                            complete=True, hashes=hashes))
        return result, raw

    def other_path(self, sample):
        slot, = (r for r in self.inputs.schedule.values() if
                 (r["path"], r["model"], r["signal"]) == ("zero", sample.slot["model"], sample.slot["signal"]))
        prior = sample.previous
        previous = dict(prior, slot=self.inputs.schedule[slot["previous_slot"]]) if prior else None
        return replace(sample, slot=slot, previous=previous)


def toy_step(samples, sample) -> TestInput:
    """Имитация доверенного отправителя на одном счете, с нулевым бюджетом"""
    inputs, slot, account = samples.inputs, sample.slot, sample.account
    model, signal = slot["model"], slot["signal"]
    bound = inputs.bind_own(account, sample.inventory, sample.inventory_sha256)
    lock = json.loads(bound.packet.lock)
    active = {r["security_id"] for r in account.marks if r["active"] == "1"}
    first = next(r for r in account.holdings if r["security_id"] in active)
    limit = floor(105 * Fraction(first["mark_usd"]))
    cost = inputs.r20.FEE_FACTOR * Fraction(limit, 100)
    wanted = floor(Fraction(account.state["settled_usd"]) / cost) + 1
    records = []
    for row in account.holdings:
        sid, held = row["security_id"], int(row["held_shares"])
        qty = held if sid in active else 0
        if sid == first["security_id"]:
            qty += wanted
        records.append(dict(model=model, signal=signal, security_id=sid, rule_status="CELL", target_shares=str(qty)))
    targets = inputs.r29.table(records, inputs.r29.TARGETS)
    fields = dict(ledger_sha256=sample.inventory_sha256, bound_sha256=bound.inventory_sha256,
                  packet_lock_sha256=digest(bound.packet.lock))
    decision = encode(dict(slot=slot, mode="OWN", **fields, targets_sha256=digest(targets)))
    prior = dict(sample.previous, end_sha256=digest(encode([TEST, sample.previous["slot"]]))) if sample.previous else None
    begin = dict(event="BEGIN", slot=slot, mode="OWN", previous_sha256=prior["end_sha256"] if prior else None,
                 remaining=ZERO_BUDGET, inputs=dict(**fields, hashes=json.loads(sample.inventory)["hashes"],
                 matrices={k: item["matrix_sha256"] for k, item in lock["matrices"].items()}))
    end = dict(event="END", begin_sha256=digest(encode(begin)), status="PASS", reason="", exit_code=0,
               cases=SEMANTIC_CASES, evidence_sha256=digest(encode([TEST, model, signal])),
               targets_sha256=digest(targets))
    origin = encode(dict(scope=TEST, authorization=DENIED, attempt_sha256=digest(encode([TEST, slot])),
                         decision_sha256=digest(decision), previous=prior, begin=begin, end=end))
    return TestInput(slot=slot, account=account, inventory=sample.inventory, inventory_sha256=sample.inventory_sha256,
                     previous=sample.previous, targets=targets, decision=decision, decision_sha256=digest(decision),
                     origin=origin, origin_sha256=digest(origin), test_only=True)
