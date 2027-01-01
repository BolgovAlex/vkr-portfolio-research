"""Связь решения, подтверждений и следующего счета TEST"""

from dataclasses import asdict
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r160 import feed


def _answer(status, choice=None, m=None):
    return dict(
        status=status, choice=choice, m=m, orders=None, release=None, fills=None,
        ledger=None, next_book=None, next_choice=None, next_m=None,
    )


def _next_plan(planner, book):
    try:
        return planner(book)
    except ValueError as exc:
        # Первый перенос уже состоялся, отказ относится ко второму расчету
        reason = str(exc)
        return dict(status="STOP", reason=reason if reason.startswith("STOP ") else "Второй расчет остановлен")


def desk(s, variant, *, choose, markowitz, release, advance):
    """Провести одну пробу и рассчитать следующий план без второго исполнения"""
    feed.validate(s)
    if variant not in feed.VARIANTS:
        raise ValueError("STOP вариант")

    choice, m = choose(s), markowitz(s)
    result = _answer(choice["status"], choice, m)
    if choice["status"] in ("CONFLICT", "EMPTY"):
        return result
    if choice["status"] != "PLAN":
        raise ValueError("STOP неизвестное решение")

    packet = feed.order(s, choice["q"])
    if not packet.ok:
        raise ValueError("STOP недопустимый пакет")
    result["orders"] = dict(buy=packet.buy, sell=packet.sell)
    scenario = feed.fills(packet, variant)
    if scenario is None:
        result["status"] = "SKIP"
        return result

    sold, proposed = scenario
    confirmation = release(s, packet, sold)
    status = confirmation["status"]
    result.update(status=status, release=confirmation)
    if status == "UNKNOWN":
        return result
    if status not in ("RELEASE", "WAIT") or not feed.vector(sold):
        raise ValueError("STOP подтверждение продаж")
    if any(done > planned for done, planned in zip(sold, packet.sell, strict=True)):
        raise ValueError("STOP лишняя продажа")
    if (status == "RELEASE") != (sold == packet.sell):
        raise ValueError("STOP очередь продаж и покупок")
    allowed = packet.buy if status == "RELEASE" else feed.ZERO
    if confirmation["buy"] != allowed:
        raise ValueError("STOP разрешенные покупки")
    bought = proposed if status == "RELEASE" else feed.ZERO
    if not feed.vector(bought) or any(
        done > planned for done, planned in zip(bought, allowed, strict=True)
    ):
        raise ValueError("STOP лишняя покупка")

    book, ledger = advance(s, packet, sold, bought)
    result.update(
        fills=dict(sold=sold, bought=bought), ledger=ledger, next_book=asdict(book),
        next_choice=_next_plan(choose, book), next_m=_next_plan(markowitz, book),
    )
    return result
