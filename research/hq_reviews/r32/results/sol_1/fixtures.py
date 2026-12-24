"""Подготовить контрольную передачу в памяти по prefixes.reference и transfer.probe"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, TypedDict

from .sources import HQ, PILOT, R31_ASTRA, R31_SOL, R32, digest, encode, require, verify

if TYPE_CHECKING:
    from research.hq_reviews.r26.results.sol_1.decision import DecisionInput


ZERO = dict(decisions=0, kelly=0, markowitz=0)
HANDOFF = f"{R32}/inputs/handoff.csv"
PREFIXES = f"{R32}/prefixes.csv"
PUBLISHED = f"{R31_ASTRA}/output/test_only.json"


class Request(TypedDict):
    slot: dict
    account: DecisionInput
    inventory: bytes
    inventory_sha256: str
    delivery: dict[str, bytes]
    previous: dict | None
    previous_document_sha256: str | None
    prefix_sha256: str
    real_limit: dict


class Fixtures:
    def __init__(self, inputs):
        self.inputs = inputs
        self.api = inputs.r31.r29
        store = inputs.module(f"{R31_SOL}/samples.py", f"{R31_SOL}/own.py", f"{R31_SOL}/arithmetic.py")
        self.samples = store.Samples(inputs.r31)
        self.handoff = {row["slot"]: row for row in self.rows(HANDOFF)}
        self.prefixes = {row["slot"]: row for row in self.rows(PREFIXES)}
        self.closes = {row["previous_slot"]: row for row in self.rows(f"{HQ}/r30/results/sol_2/output/handoffs.csv")}
        self.state = json.loads(inputs.read(PUBLISHED))
        require(len(self.handoff) == len(self.prefixes) == len(self.state["results"]) == 6 and len(self.closes) == 3,
                ("fixtures",), "неполные контрольные входы")

    def rows(self, path, fields=None):
        return self.api.rows(self.inputs.read(path), fields)

    def prefix(self, n: int) -> bytes:
        # Формат prefixes.reference, без запуска общей программы
        source = self.state
        return encode(dict(source, journal=dict(source["journal"], events=source["journal"]["events"][:2*n]),
                           manifest=dict(source["manifest"], commitments=source["manifest"]["commitments"][:n]),
                           results=source["results"][:n]))

    def request(self, number: int) -> Request:
        name = str(number)
        slot = self.inputs.schedule[name]
        sample = self.samples.account(name)
        pin = self.prefixes[name]
        control = self.handoff[name]
        key = slot["model"], slot["signal"]
        prefix = self.prefix(number)
        verify(prefix, pin["after_sha256"], key, "контрольного префикса")
        if number == 1:
            require(pin["before_sha256"] == "", key, "записан префикс до первого шага")
        else:
            verify(self.prefix(number-1), pin["before_sha256"], key, "префикса до шага")

        begin, end = self.state["journal"]["events"][2*number-2:2*number]
        report = self.state["results"][number-1]
        previous = sample.previous
        previous_pin = pin["previous_document_sha256"] or None
        if slot["previous_slot"]:
            close = self.closes[slot["previous_slot"]]
            prior = dict(slot=self.inputs.schedule[close["previous_slot"]], snapshot_sha256=close["snapshot_sha256"],
                         inventory_sha256=close["inventory_sha256"])
            require(previous == prior and (close["path"], close["model"], close["signal"]) ==
                    (slot["path"], *key), key, "снимок отличается от передачи учета")
            verify(encode(prior), previous_pin, key, "контрольного документа предыдущего снимка")
        else:
            require(previous is None and previous_pin is None, key, "неожиданный снимок до первого слота")

        targets = self.inputs.read(f"{PILOT}/decisions/{key[0]}_{key[1]}/targets.csv")
        verify(targets, control["targets_sha256"], key, "таблицы целых для контрольного входа")
        decision = encode(dict(slot=slot, mode="OWN", **report["inventory"], targets_sha256=digest(targets)))
        complete = dict(previous, end_sha256=begin["previous_sha256"]) if previous else None
        origin = encode(dict(scope="TEST_ONLY", authorization="NOT_GRANTED",
                             attempt_sha256=self.state["journal"]["attempt_sha256"],
                             decision_sha256=digest(decision), previous=complete, begin=begin, end=end))
        require(report["begin_sha256"] == control["begin_sha256"] and
                report["end_sha256"] == control["end_sha256"] == pin["end_sha256"] and
                digest(origin) == control["origin_sha256"] and end["targets_sha256"] == control["targets_sha256"],
                key, "контроль не воспроизвел байты transfer.probe")
        return Request(slot=slot, account=sample.account, inventory=sample.inventory,
                       inventory_sha256=sample.inventory_sha256,
                       delivery=dict(targets=targets, decision=decision, origin=origin, prefix=prefix),
                       previous=previous, previous_document_sha256=previous_pin,
                       prefix_sha256=pin["after_sha256"], real_limit=dict(ZERO))
