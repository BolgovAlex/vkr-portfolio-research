"""Кассовая диагностика таблицы, которую Sol 2 уже зафиксировал"""
import csv
from fractions import Fraction

from research.hq_reviews.r29.results.sol_1.sources import digest, require, verify
from research.hq_reviews.r37.results.sol_1 import allocation
from research.hq_reviews.r37.results.sol_2.process_call import PreparedCall


def verify_state(call, lock_sha256):
    """Связать байты счета с описью PreparedCall и отдельным хешем Sol 2"""
    require(call is not None, (), "нет подготовленного счета", "UNKNOWN")
    require(isinstance(call, PreparedCall), (), "ожидается PreparedCall")
    slot, job = call.slot, call.job
    key = slot["model"], slot["signal"]
    require(call.control_hash() == call.commitment, key, "изменилась опись подготовленного вызова")
    packet, active = allocation.feasibility._verify_bound(slot, call.bound, lock_sha256)
    require(
        (slot["path"], slot["authorization"], slot["slot"], *key) ==
        ("nominal", "NOT_GRANTED", job["slot"], job["model"], job["signal"])
        and job["packet_lock_sha256"] == lock_sha256,
        key, "вход относится к другому заданию",
    )

    hashes = {name: digest(raw) for name, raw in packet.files.items()}
    require(hashes == call.description["input_sha256"] and all(
        call.files.get(f"input/{name}") == (len(raw), hashes[name]) for name, raw in packet.files.items()
    ), key, "байты счета отличаются от описи рабочей папки")
    return packet, active


def diagnose(call, raw, *, lock_sha256, targets_sha256) -> dict:
    """Вернуть прежнюю диагностику R37 с ключом счета и статусом выдачи"""
    try:
        packet, active = verify_state(call, lock_sha256)
        key = packet.model, packet.signal
        verify(raw, targets_sha256, key, "зафиксированные байты целей")
        result = allocation.calculate(packet, active, raw)
        require(0 <= Fraction(result["reserve_usd"]) <= Fraction(result["settled_usd"]),
                key, "резерв покупок превышает доступную кассу")
        return dict(model=key[0], signal=key[1], status="PASS", submission="STOP", **result)
    except (AttributeError, KeyError, TypeError, csv.Error, ArithmeticError) as error:
        raise ValueError(f"неверный вход кассовой проверки ({error})") from None
