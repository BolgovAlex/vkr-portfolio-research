"""Авторские входы и сверка стыка с Terra A до цен"""

import json
from typing import TypedDict

from .packet import DECISION_HASHES, HOLDINGS_FIELDS, SUBMISSION_FIELDS, build
from .sources import HQ, PILOT, R29, R30, SOL1, TERRA, digest, encode, require, verify


BOOK = ("model", "signal")
PACKET_KEY = (*BOOK, "execution")
REPLAY = f"{R29}/results/astra/output/replay.csv"
SHORT = f"{R30}/inputs/short.csv"
EARLY = f"{R30}/inputs/early.csv"
RECEIPTS = ("slot", "path", *PACKET_KEY, "previous_slot", "previous_snapshot_sha256", *DECISION_HASHES,
            "decision_sha256", "submission_sha256", "order_count", "positions", "zero_positions",
            "orders_sha256", "packets_sha256", "holdings_sha256", "packet_commitment", "holdings_commitment",
            "r29_holdings_bytes", "holdings_rows", "terra_gate", "execution_prices", "status")


class ReplayInput(TypedDict):
    slot: dict[str, str]
    account: object
    inventory: bytes
    inventory_sha256: str
    targets: bytes
    decision: bytes
    decision_sha256: str
    previous: dict | None


def book(row):
    return tuple(row[field] for field in BOOK)


class Fixtures:
    def __init__(self, inputs):
        self.inputs = inputs
        self.api = inputs.r29
        self.slots = inputs.schedule
        module = inputs.module(f"{SOL1}/controls.py", f"{SOL1}/binding.py", f"{SOL1}/submission.py")
        self.accounts = module.SavedAccounts(self.api.Sources(inputs.root))
        replay = self.rows(REPLAY)
        self.replay = {row["slot"]: row for row in replay}
        self.short = {row["slot"]: row for row in self.rows(SHORT)}
        self.targets = [row for role in ("astra", "sol_1")
                        for row in self.rows(f"{HQ}/r27/results/{role}/output/targets.csv", self.api.TARGETS)]
        require(len(replay) == len(self.replay) == 6 and len(self.targets) == 106, ("replay",), "неполный пример R29")

    def rows(self, name, fields=None):
        return self.api.rows(self.inputs.read(name), fields)

    def previous(self, slot, inventory_sha256):
        name = slot["previous_slot"]
        if not name:
            return None
        prior, receipt = self.slots[name], self.short[name]
        require((receipt["path"], *book(receipt), receipt["through"]) ==
                (prior["path"], *book(prior), slot["signal"]), (name,), "снимок штаба другого окна")
        return dict(slot=prior, snapshot_sha256=receipt["snapshot_sha256"], inventory_sha256=inventory_sha256)

    def replay_input(self, slot_id) -> ReplayInput:
        slot, receipt = self.slots[slot_id], self.replay[slot_id]
        require((receipt["path"], *book(receipt)) == (slot["path"], *book(slot)) and
                receipt["mode"] == "REPLAY" and receipt["evidence"] == receipt["r27_match"] == "PASS"
                and receipt["certificates"] == "4" and receipt["searches"] == "0",
                (slot_id,), "решение Astra не подтверждено")
        account, inventory = self.accounts.prepare(book(slot))
        ledger = receipt["ledger_sha256"]
        verify(inventory, ledger, (slot_id,), "описи в квитанции Astra")
        targets = self.api.table((row for row in self.targets if book(row) == book(slot)), self.api.TARGETS)
        decision = encode(dict(slot=slot, mode=receipt["mode"], **{n: receipt[n] for n in DECISION_HASHES}))
        return ReplayInput(slot=slot, account=account, inventory=inventory, inventory_sha256=ledger, targets=targets,
                           decision=decision, decision_sha256=self.inputs.notes["replay_decision_sha256"][slot_id],
                           previous=self.previous(slot, ledger))

    def empty_input(self) -> ReplayInput:
        pin = self.inputs.notes["synthetic_empty"]
        example = self.replay_input(pin["slot"])
        empty = self.api.table(
            (dict(row, rule_status="CELL", target_shares="0") for row in self.api.rows(example["targets"])),
            self.api.TARGETS,
        )
        stamp = dict(json.loads(example["decision"]), targets_sha256=pin["targets_sha256"])
        example.update(targets=empty, decision=encode(stamp), decision_sha256=pin["decision_sha256"])
        return example

    def january_cash(self):
        ref, = (r for r in self.rows(EARLY) if r["model"] == "H" and r["change"] == "CASH")
        account, inventory = self.accounts.prepare(book(ref), cash_change=1)
        verify(inventory, ref["inventory_sha256"], book(ref), "январской описи штаба")
        require(account.state["nav_usd"] == ref["nav_usd"] and
                (ref["own_prepare"], ref["replay_bind"], ref["archive_proof_in_own"]) == ("PASS", "STOP", "STOP"),
                book(ref), "январская опись не совпала с контролем")
        return account, inventory, ref


def archive(fixtures):
    inputs, api = fixtures.inputs, fixtures.api
    jobs = [fixtures.replay_input(n) for n in inputs.notes["replay_decision_sha256"]]
    built = [build(inputs.root, **job) for job in jobs]

    ref_packets = fixtures.rows(f"{PILOT}/full/packets.csv", api.PACKETS)
    ref_orders = fixtures.rows(f"{PILOT}/full/orders.csv", api.ORDERS)
    ref_holdings = fixtures.rows(f"{PILOT}/prefix/holdings.csv")
    terra_samples = {book(row): row for row in fixtures.rows(f"{TERRA}/sample_pins.csv")}
    terra_packets = {book(row): row for row in fixtures.rows(f"{TERRA}/packet_pins.csv") if row["path"] == "nominal"}
    prepare = inputs.module(f"{HQ}/r27/results/terra_a/bridge.py").prepare
    sol2 = fixtures.rows(f"{R29}/results/sol_2/output/archive.csv")
    h_prefix, = [r for r in sol2 if (r["phase"], r["path"], r["model"]) == ("prefix", "nominal", "H")]
    require(h_prefix["snapshot_sha256"] == fixtures.short["1"]["snapshot_sha256"] and h_prefix["status"] == "PASS",
            ("1",), "расходятся закрепленные снимки первого окна H")

    receipts = []
    for job, result in zip(jobs, built, strict=True):
        slot = job["slot"]
        key = book(slot)
        sent = [r for r in ref_orders if book(r) == key]
        pack = [r for r in ref_packets if book(r) == key]
        old_holdings = [{field: r[field] for field in HOLDINGS_FIELDS} for r in ref_holdings if book(r) == key]
        ordered = sorted(old_holdings, key=lambda row: row["security_id"])
        old_sha = digest(api.table(old_holdings, HOLDINGS_FIELDS))
        hold_sha = digest(api.table(ordered, HOLDINGS_FIELDS))
        orders, packets = api.table(sent, api.ORDERS), api.table(pack, api.PACKETS)
        orders_sha, packets_sha = digest(orders), digest(packets)
        require((result["orders"], result["packets"]) == (orders, packets),
                key, "байты подач или описи отличаются от R25")
        target_pin = terra_packets[key]
        require(len(pack) == 1 and len(sent) == int(pack[0]["order_count"]) == int(fixtures.short[slot["slot"]]["outcomes"])
                and len(ordered) == int(fixtures.replay[slot["slot"]]["positions"]),
                key, "контрольный размер пакета или состава изменился")
        require((orders_sha, packets_sha) == (target_pin["orders_sha256"], target_pin["packets_sha256"])
                and old_sha == terra_samples[key]["holdings_sha256"], key, "хеши эталона R25 не совпали с Terra A R29")

        # Независимый прием документа по R25 и контрольным привязкам Terra A
        commitments = dict(
            slot=slot, decision_sha256=job["decision_sha256"], orders_sha256=orders_sha, packets_sha256=packets_sha,
            holdings_sha256=hold_sha, packet_commitment=target_pin["commitment_sha256"],
            holdings_commitment=digest(encode([slot["path"], *key, "1", hold_sha])),
        )
        require(commitments.keys() == SUBMISSION_FIELDS, key, "другая схема документа подачи")
        expected_doc = encode(commitments)
        verify(result["submission"], digest(expected_doc), key, "документа подачи")
        require(result["submission_sha256"] == digest(expected_doc), key, "другой SHA-256 документа подачи")
        verify(result["holdings"], hold_sha, key, "полных остатков")
        require(api.rows(result["holdings"], HOLDINGS_FIELDS) == ordered, key, "состав остатков отличается от R25")
        prepare(inputs.root, result["orders"], orders_sha, result["packets"], packets_sha, legacy=False)

        previous = job["previous"]
        record = {field: slot[field] for field in ("slot", "path", *PACKET_KEY, "previous_slot")}
        checked_decision = json.loads(job["decision"])
        record.update({field: checked_decision[field] for field in DECISION_HASHES})
        record.update({field: value for field, value in commitments.items() if field != "slot"})
        record.update(previous_snapshot_sha256=previous["snapshot_sha256"] if previous else "",
                      submission_sha256=result["submission_sha256"], order_count=len(sent), positions=len(ordered),
                      zero_positions=sum(r["held_shares"] == "0" for r in ordered),
                      r29_holdings_bytes="MATCH" if hold_sha == old_sha else "REORDERED",
                      holdings_rows="MATCH", terra_gate="PASS", execution_prices="NOT_READ", status="PASS")
        receipts.append(record)
    require(sum(record["order_count"] for record in receipts) == 64, ("packets",), "ожидалось 64 подачи")
    return receipts
