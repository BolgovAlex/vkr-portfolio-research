"""Принять Handoff R30 на следующий сигнал в режиме OWN"""

import csv
import json

from .sources import LAST, MODE, SLOT_KEY, Inputs, Refusal, digest, document, exact, require, sha_field, verify


PREVIOUS_FIELDS = {"slot", "snapshot_sha256", "inventory_sha256"}
AMOUNTS = ("nav_usd", "settled_usd", "unsettled_usd", "rights_usd")


def _match_account(account, decision, ledger, key):
    expected = account.model, account.as_of
    require((decision.state.get("model"), decision.state.get("signal")) == expected,
            key, "состояние решения другой книги или даты")
    holdings, marks = {}, {}
    for row in decision.holdings:
        sid = row.get("security_id")
        issue = *key, sid
        require(type(sid) is str and sid and sid not in marks and
                (row.get("model"), row.get("signal")) == expected, issue, "повторный или чужой выпуск решения")
        quantity = exact(row.get("held_shares"), issue, "количество")
        require(quantity.denominator == 1 and quantity >= 0, issue, "остаток должен быть целым неотрицательным")
        if quantity > 0:
            holdings[sid] = quantity
        marks[sid] = exact(row.get("mark_usd"), issue, "сигнальная цена")
    require(holdings == dict(account.positions), key, "количества решения не совпадают со снимком")
    measured = ledger.measure(account, marks)
    values = measured.nav, measured.settled, measured.unsettled, measured.rights
    for name, value in zip(AMOUNTS, values, strict=True):
        require(exact(decision.state.get(name), key, name) == value, key, f"{name} не совпадает с оценкой снимка")


def prepare(root, next_slot, handoff, *, account_bytes, account_sha256, inventory_sha256):
    """Сверить два хеша счета, принятую опись и прогноз, вернуть PinnedPacket"""
    key = ()
    last_date = ""
    try:
        key = tuple(next_slot.get(field, "") for field in SLOT_KEY)
        verify(account_bytes, account_sha256, key, "байтов закрытого счета")
        require(handoff is not None, key, "нет передачи Sol 2", "UNKNOWN")
        verify(handoff.inventory, inventory_sha256, key, "байтов описи учета")
        inputs = Inputs(root)
        num = next_slot.get("slot")
        require(type(next_slot) is dict and num in ("7", "8", "9") and next_slot == inputs.schedule.get(num)
                and (next_slot["path"], next_slot["signal"], next_slot["authorization"]) ==
                ("nominal", LAST, "NOT_GRANTED"), key, "слот вне следующего сигнала R33")

        previous = handoff.previous
        require(type(previous) is dict and previous.keys() == PREVIOUS_FIELDS, key, "неверная схема Handoff")
        prior = inputs.schedule[next_slot["previous_slot"]]
        require(previous["slot"] == prior and prior["slot"] in ("4", "5", "6") and
                (prior["path"], prior["model"], prior["end"]) ==
                (next_slot["path"], next_slot["model"], next_slot["signal"]),
                key, "предыдущий слот другого счета, пути или окна")
        require(previous["inventory_sha256"] == inventory_sha256, key, "SHA описи не совпадает с Handoff")
        snapshot_pin = previous["snapshot_sha256"]
        sha_field(snapshot_pin, key, "внутреннего снимка")
        recorded = document(account_bytes, key, "закрытого счета")
        require(type(recorded.get("version")) is int, key, "неверная версия снимка")
        ledger = inputs.ledger
        account = ledger.restore(recorded, None, expected_sha256=snapshot_pin)
        require((account.model, account.as_of, account.mode) == (prior["model"], prior["end"], MODE),
                key, "закрытый счет другой книги, даты или конвенции")
        last_date = account.as_of
        _match_account(account, handoff.decision, ledger, key)

        bound = inputs.binder.bind_decision(inputs.root, handoff.decision, handoff.inventory,
                                            inventory_sha256, mode="OWN")
        packet = bound.packet
        lock = json.loads(packet.lock)
        require(bound.inventory == handoff.inventory and bound.inventory_sha256 == inventory_sha256 and
                (packet.model, packet.signal, lock["execution"]) ==
                (next_slot["model"], next_slot["signal"], next_slot["execution"]) and
                digest(packet.files["forecast.json"]) == lock["hashes"]["forecast.json"] == next_slot["forecast_sha256"],
                key, "опись или прогноз другого сигнала")
        return bound
    except Refusal as error:
        error.last_accepted_date = last_date
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error, ImportError) as error:
        issue = getattr(error, "issue", {})
        status = issue.get("status", getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"))
        where = (*key, issue["security_id"]) if "security_id" in issue else getattr(error, "key", key)
        raise Refusal(status, where, issue.get("reason", getattr(error, "strerror", str(error))), last_date) from None
