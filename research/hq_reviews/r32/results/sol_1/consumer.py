"""Принять TEST_ONLY-передачу R32 и вернуть арифметику Sol 1"""

import csv
import json

from .prefix import completed
from .sources import SLOT_KEY, Inputs, Refusal, digest, encode, require, verify


DELIVERY_FIELDS = {"targets", "decision", "origin", "prefix"}
TEST = "TEST_ONLY"
DENIED = "NOT_GRANTED"


def _real_limit(limit, key):
    require(type(limit) is dict and limit.keys() == {"decisions", "kelly", "markowitz"}
            and all(type(value) is int and value == 0 for value in limit.values()),
            key, "реальный лимит должен содержать три целых нуля")


def _current(inputs, slot, account, inventory, inventory_sha256, delivery, step, previous, key):
    bound = inputs.r31.bind_own(account, inventory, inventory_sha256)
    packet = bound.packet
    lock = json.loads(packet.lock)
    require(bound.inventory == inventory and
            (packet.model, packet.signal, lock["execution"]) == (slot["model"], slot["signal"], slot["execution"]),
            key, "привязан другой счет или следующая сессия")
    invoice = dict(ledger_sha256=inventory_sha256, bound_sha256=bound.inventory_sha256,
                   packet_lock_sha256=digest(packet.lock))
    begin, end = step.begin, step.end
    described = dict(**invoice, hashes={name: digest(raw) for name, raw in packet.files.items()},
                     matrices={kind: ref["matrix_sha256"] for kind, ref in lock["matrices"].items()})
    require(described == begin["inputs"], key, "BEGIN не соответствует счету, прогнозу или матрицам")
    require(step.report["size"] == len(account.holdings), key, "число целых не покрывает состав")
    verify(delivery["targets"], end["targets_sha256"], key, "целей решения")
    expected = encode(dict(slot=slot, mode="OWN", **invoice,
                           targets_sha256=end["targets_sha256"]))
    require(delivery["decision"] == expected, key, "документ решения другого счета, слота или целей")
    previous_ref = dict(previous, end_sha256=begin["previous_sha256"]) if previous else None
    origin = encode(dict(scope=TEST, authorization=DENIED, attempt_sha256=inputs.notes["attempt_sha256"],
                         decision_sha256=digest(expected), previous=previous_ref, begin=begin, end=end))
    require(delivery["origin"] == origin, key, "origin не совпадает с префиксом или предыдущим снимком")


def receive(root, slot, account, inventory, inventory_sha256, delivery, *,
            previous, previous_document_sha256, prefix_sha256, real_limit):
    """Проверить внешние описи, весь префикс и вход счета до расчета кассы"""
    key = ()
    last_date = ""
    try:
        key = tuple(slot.get(name, "") for name in SLOT_KEY)
        _real_limit(real_limit, key)
        require(type(delivery) is dict and delivery.keys() == DELIVERY_FIELDS
                and all(type(raw) is bytes for raw in delivery.values()), key, "неверные четыре части передачи")
        verify(delivery["prefix"], prefix_sha256, key, "префикса")
        verify(inventory, inventory_sha256, key, "описи учета")

        inputs = Inputs(root)
        index = slot.get("slot")
        require(type(slot) is dict and index in ("1", "2", "3", "4", "5", "6")
                and slot == inputs.schedule.get(index) and slot["path"] == "nominal"
                and slot["authorization"] == DENIED, key, "слот вне закрепленного TEST_ONLY")
        account_date = inputs.r31.r30._previous(inputs.schedule, slot, previous, inventory_sha256, key)
        if previous is None:
            require(previous_document_sha256 is None, key, "у первого слота нет хеша предыдущего снимка")
        else:
            verify(encode(previous), previous_document_sha256, key, "документа предыдущего снимка")
        last_date = account_date

        step = completed(inputs, inputs.schedule, slot, delivery["prefix"])
        _current(inputs, slot, account, inventory, inventory_sha256, delivery, step, previous, key)
        diagnostic = inputs.own._diagnostics(inputs.r31, account, delivery["targets"], slot)
        return dict(scope=TEST, authorization=DENIED, rows=diagnostic["rows"], cash=diagnostic["cash"])
    except Refusal as error:
        error.last_accepted_date = last_date
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error, ImportError) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        raise Refusal(status, getattr(error, "key", key), getattr(error, "strerror", str(error)), last_date) from None
