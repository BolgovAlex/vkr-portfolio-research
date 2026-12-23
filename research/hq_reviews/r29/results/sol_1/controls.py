"""Авторские сверки январской очереди и короткого архива"""

from collections import Counter
import json
from pathlib import Path

from .binding import bind_decision
from .sources import (
    BOOK, DECISION, ORDERS, PACKAGE, PACKETS, PILOT, R26, R27, R28, R29, TARGETS,
    Refusal, digest, require, rows, table, verify,
)
from .submission import JOURNAL, R22, canonical_orders, submit


EARLY = ("model", "signal", "change", "scope", "mode", "status", "nav_usd", "settled_usd", "positions",
         "ledger_sha256", "bound_sha256", "packet_lock_sha256", "old_inventory", "old_proof",
         "old_proof_sha256", "reason", "search")
RECEIPTS = ("path", "slot", *PACKAGE, "order_count", "targets_sha256", "orders_sha256", "packets_sha256",
            "terra_a_prepare", "execution_prices")


class SavedAccounts:
    def __init__(self, sources):
        self.sources = sources
        self.prior, self.inherited = sources.prior()
        self.intake, self.catalog = self.inherited.catalog()
        self.api = sources.module(DECISION)
        self.states = rows(sources.read(f"{R28}/results/sol_2/output/state.csv"), self.intake.STATE)
        self.holdings = rows(sources.read(f"{PILOT}/prefix/holdings.csv"), self.intake.HELD)
        self.transfers = self.select_saved(rows(sources.read(f"{R29}/inputs/transfers.csv")))

    def select_saved(self, records):
        return {tuple(row[name] for name in BOOK): row for row in records
                if row["signal"] in self.prior.SHORT}

    def prepare(self, key, *, cash_change=0, added_share=""):
        state = dict(self.select_saved(self.states)[key])
        positions = [dict(row) for row in self.holdings if tuple(row[field] for field in BOOK) == key]
        if cash_change or added_share:
            money = self.sources.module(f"{R26}/results/sol_2/month_ledger.py")
            delta = cash_change
            if added_share:
                item, = (row for row in positions if row["security_id"] == added_share and int(row["held_shares"]) > 0)
                item["held_shares"] = str(int(item["held_shares"]) + 1)
                delta += money.money(item["mark_usd"])
            state["settled_usd"] = money.text(money.money(state["settled_usd"]) + cash_change)
            state["nav_usd"] = money.text(money.money(state["nav_usd"]) + delta)
        signal = key[1]
        decision = self.api.prepare(state, positions, inventory_complete=True,
                                    inventory_as_of_utc=signal+"T23:00:00+00:00",
                                    **self.prior.window_inputs(self.catalog, signal))
        forecast = self.catalog.forecast(*key)
        files = {**forecast.files, **self.prior.serialize(self.intake, decision)}
        inventory = self.intake.encode(dict(model=key[0], signal=signal, complete=True,
                                          hashes={name: digest(raw) for name, raw in files.items()}))
        return decision, inventory


class UnopenedEvidence:
    def __fspath__(self):
        raise AssertionError("архивная проверка дошла до свидетельства после подмены счета")


def _reject_old_evidence(sources, account, key, packet):
    evidence = f"{PILOT}/decisions/{key[0]}_{key[1]}"
    if key[0] == "M":
        name = f"{evidence}/certificates.json"
        consumer = account.inherited.adapter()
        reason = "опись пакета отличается от закрепленной"
    else:
        name = f"{evidence}/proof.json"
        sources.read(f"{R28}/results/astra/inputs.json")
        consumer = sources.module(f"{R28}/results/astra/kelly.py")
        reason = "independent manifest mismatch"
    sources.read(name)
    try:
        consumer.verify(sources.root, packet, UnopenedEvidence(), Path("unused"))
    except consumer.Refusal as error:
        require(error.status == "STOP" and reason in str(error), key, "свидетельство отклонено по другой причине")
        return error.status, sources.manifest["sha256"][name]
    raise Refusal("STOP", key, "архивное свидетельство принято на другом счете")


def january(sources, account):
    fixtures = rows(sources.read(f"{R29}/inputs/january.csv"))
    counts = Counter((row["model"], row["change"]) for row in fixtures)
    require(counts == Counter((model, change) for model in ("H", "B", "M") for change in ("NONE", "CASH", "SHARE")),
            ("january",), "другой набор январских примеров")
    for item in fixtures:
        key = tuple(item[field] for field in BOOK)
        change = item["change"]
        saved = change == "NONE"
        require(key[1] == "2020-01-31" and item["search"] == "NOT_RUN",
                key, "другая дата или след поиска в январской описи")
        decision, raw = account.prepare(key, cash_change=int(item["cash_change_usd"]), added_share=item["added_share"])
        pin = item["inventory_sha256"]
        verify(raw, pin, key, "январская опись штаба")
        require((decision.state["nav_usd"], decision.state["settled_usd"], str(len(decision.holdings))) ==
                (item["nav_usd"], item["settled_usd"], item["positions"]), key, "другой январский счет")
        for mode in ("REPLAY", "OWN"):
            expected = item["r28_bind"] if mode == "REPLAY" else "PASS"
            record = {field:item[field] for field in (*BOOK, "change", "scope", "nav_usd", "settled_usd", "positions")}
            record.update(mode=mode, ledger_sha256=pin, bound_sha256="", packet_lock_sha256="",
                          old_inventory="", old_proof="", old_proof_sha256="", reason="", search="NOT_RUN")
            try:
                bound = bind_decision(sources.root, decision, raw, pin, mode=mode)
            except Refusal as error:
                require(expected == error.status and "отличается от ожидаемого" in str(error),
                        key, f"{change} {mode}: {error}")
                record.update(status=error.status, reason=str(error))
            else:
                require(expected == "PASS", key, f"{change} {mode}: ожидался отказ")
                lock_sha = digest(bound.packet.lock)
                record.update(status="PASS", bound_sha256=bound.inventory_sha256, packet_lock_sha256=lock_sha)
                if mode == "OWN":
                    require(bound.inventory == raw and bound.inventory_sha256 == pin and
                            json.loads(bound.packet.lock)["hashes"] == json.loads(raw)["hashes"],
                            key, "OWN переписал опись учета")
                    if not saved:
                        _, old = account.prepare(key)
                        old_pin = account.transfers[key]["ledger_sha256"]
                        try:
                            bind_decision(sources.root, decision, old, old_pin, mode="OWN")
                        except Refusal as error:
                            require(error.status == "STOP" and "файлы отличаются" in str(error),
                                    key, "прежняя опись отклонена по другой причине")
                            record["old_inventory"] = error.status
                        else:
                            raise Refusal("STOP", key, "прежняя опись принята на другом счете")
                        record["old_proof"], record["old_proof_sha256"] = _reject_old_evidence(sources, account, key, bound)
                else:
                    ref = account.transfers[key]
                    require((pin, bound.inventory_sha256, lock_sha) ==
                            (ref["ledger_sha256"], ref["bound_sha256"], ref["packet_lock_sha256"]),
                            key, "изменена архивная привязка R28")
            yield record


def archive(sources, account, out):
    slots = [slot for slot in sources.slots() if slot["path"] == "nominal" and slot["signal"] in account.prior.SHORT]
    require(len(slots) == 6, ("pilot",), "неполный календарь короткого опыта")
    targets = [row for role in ("astra", "sol_1")
               for row in rows(sources.read(f"{R27}/results/{role}/output/targets.csv"), TARGETS)]
    require(len(targets) == 106, ("pilot",), "неполная опись целей R27")
    terra_prepare = sources.module(f"{R27}/results/terra_a/bridge.py").prepare
    packet_rows, order_rows, journal, receipts = [], [], [], []
    for slot in slots:
        key = tuple(slot[field] for field in BOOK)
        ref = account.transfers[key]
        require(ref["evidence"] == ref["prepare"] == "PASS", key, "архивная цель не принята")
        pins = sources.manifest["pilot"]["_".join(key)]
        decision, inventory = account.prepare(key)
        bound = bind_decision(sources.root, decision, inventory, ref["ledger_sha256"], mode="REPLAY")
        lock = json.loads(bound.packet.lock)
        require(bound.inventory_sha256 == ref["bound_sha256"] and digest(bound.packet.lock) == ref["packet_lock_sha256"]
                and lock["execution"] == slot["execution"] and lock["hashes"]["forecast.json"] == slot["forecast_sha256"],
                key, "описание переданного пакета изменено")
        payload = table((r for r in targets if tuple(r[field] for field in BOOK) == key), TARGETS)
        result = submit(sources.root, slot, decision, payload, pins["targets_sha256"])
        require(all(result[name] == pins[name] for name in ("orders_sha256", "packets_sha256")),
                key, "байты подачи или описи отличаются от R25")
        terra_prepare(sources.root, result["orders"], pins["orders_sha256"],
                      result["packets"], pins["packets_sha256"], legacy=False)
        order_rows.extend(rows(result["orders"], ORDERS))
        packet_rows.extend(rows(result["packets"], PACKETS))
        journal.extend(rows(result["journal"], JOURNAL))
        receipts.append({**{field: slot[field] for field in ("path", "slot", *PACKAGE)}, **pins,
                         "terra_a_prepare": "PASS", "execution_prices": "NOT_READ"})

    order_rows = canonical_orders(order_rows)
    packet_rows.sort(key=lambda row: tuple(row[f] for f in PACKAGE))
    sources.module(R22).verify(packet_rows, order_rows)
    require((len(packet_rows), len(order_rows), len(journal)) == (6, 64, 106), ("pilot",), "другой объем подач")
    outputs = {"orders.csv":table(order_rows, ORDERS), "packets.csv":table(packet_rows, PACKETS),
               "submission_journal.csv":table(journal, JOURNAL), "packet_hashes.csv":table(receipts, RECEIPTS)}
    for name, raw in outputs.items():
        (out / name).write_bytes(raw)
    for name in ("orders.csv", "packets.csv"):
        require(outputs[name] == sources.read(f"{PILOT}/full/{name}"), (name,), "общие байты отличаются от R25")
