"""Подготовить одну подачу по отдельно закрепленным целям"""

import csv
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from .sources import (
    BOOK, DECISION, ISSUE, ORDERS, PACKAGE, PACKETS, PILOT, R26, TARGETS,
    Refusal, Sources, digest, require, rows, table, verify,
)


CHECKS = f"{R26}/results/sol_1/checks.py"
R20 = "research/hq_reviews/r20/results/sol_1/run.py"
R22 = "research/hq_reviews/r22/packets.py"
JOURNAL = ("path", "slot", "execution", *ISSUE, "held_shares", "mark_usd", "rule", "target", "raw", "sent", "limit_usd")


class AcceptedTargets:
    """Минимальный вход существующего контроля R26"""

    def __init__(self, sources, key, targets):
        self.sources = sources
        self.key = key
        self.name = f"{PILOT}/decisions/{key[0]}_{key[1]}/targets.csv"
        self.targets = targets

    def table(self, name, *columns):
        require((name, columns) == (self.name, ISSUE), self.key, "запрошена другая таблица целей")
        return self.targets

    def read(self, name):
        require(name == R20, self.key, "запрошен файл вне контроля подач")
        return self.sources.read(name)


def _index(records, key, expected, label):
    seen = {}
    for row in records:
        sid = row.get("security_id")
        issue = (*key, sid)
        require(type(sid) is str and sid and sid == sid.strip(), issue, f"неверный выпуск: {label}")
        require(all(row.get(field) == value for field, value in expected.items()),
                issue, f"другая книга или дата: {label}")
        require(sid not in seen, issue, f"повтор выпуска: {label}")
        seen[sid] = row
    return seen


def _check_account(module, decision, key, execution):
    require(set(decision.state) == set(module.STATE), key, "неполные или лишние поля счета")
    held = _index(decision.holdings, key, dict(zip(BOOK, key)), "остатки")
    marks = _index(decision.marks, key, {"signal": key[1]}, "отметки")
    require(held.keys() == marks.keys(), key, "состав счета и отметок различается", "UNKNOWN")
    cash_and_rights = [module.exact(decision.state[field], key, field) for field in module.STATE[3:]]
    require(min(cash_and_rights) >= 0, key, "отрицательная сумма в счете")
    total = sum(cash_and_rights)
    active = 0
    cutoff = module.utc(key[1]+"T23:00:00+00:00", key, "signal_at_utc")
    for sid, position in held.items():
        mark = marks[sid]
        issue = (*key, sid)
        require(set(position) == set(module.HOLDINGS) and set(mark) == set(module.MARKS),
                issue, "неполные или лишние поля выпуска")
        qty = module.exact(position["held_shares"], issue, "held_shares")
        price = module.exact(position["mark_usd"], issue, "mark_usd")
        require(qty.denominator == 1 and qty >= 0 and price > 0, issue, "неверный остаток или отметка")
        require(price == module.exact(mark["mark_usd"], issue, "mark_usd"),
                issue, "разная стоимость отметки и позиции")
        require(mark["next_session"] == execution and module.utc(mark["signal_at_utc"], issue, "signal_at_utc") == cutoff,
                issue, "отметка другого времени или сессии")
        require(mark["active"] == "1" or (mark["active"] == "0" and qty > 0),
                issue, "нужен активный выпуск или положительный остаток к выходу")
        active += mark["active"] == "1"
        total += qty * price
    require(active == 16, key, "нужны 16 активных выпусков")
    nav = module.exact(decision.state["nav_usd"], key, "nav_usd")
    require(nav > 0 and nav == total,
            key, "NAV не равен кассе, правам и оценке остатков")
    return held


def canonical_orders(records):
    def canonical_mark(raw):
        mark = format(Decimal(raw), "f")
        return mark.rstrip("0").rstrip(".") if "." in mark else mark

    return sorted((dict(row, signal_mark_usd=canonical_mark(row["signal_mark_usd"])) for row in records),
                  key=lambda row: (row["signal"], row["model"], row["execution"], row["security_id"]))


def submit(root, slot, decision, targets, targets_sha256):
    """Вернуть байты одной описи R22, подач и журнала без доступа к ценам исполнения"""
    key = ()
    try:
        key = tuple(decision.state.get(field) for field in BOOK)
        verify(targets, targets_sha256, key, "цели")
        sources = Sources(root)
        matches = [row for row in sources.slots() if row["slot"] == slot["slot"]]
        require(len(matches) == 1 and slot == matches[0], key, "строка отличается от закрепленного расписания")
        require(tuple(slot[field] for field in BOOK) == key, key, "решение другой книги или даты")
        target_rows = _index(rows(targets, TARGETS), key, dict(zip(BOOK, key)), "цели")
        module = sources.module(DECISION)
        held = _check_account(module, decision, key, slot["execution"])
        require(target_rows.keys() == held.keys(), key, "цели и счет покрывают разные выпуски")
        for sid, row in target_rows.items():
            status = row["rule_status"]
            require(status != "UNKNOWN", (*key, sid), "целое количество не доказано", "UNKNOWN")
            require(status in ("HOLD", "CELL"), (*key, sid), "неверный статус цели")

        checks = sources.module(CHECKS, local_imports=True)
        require(Path(checks.exact.__code__.co_filename).read_bytes() == sources.read(DECISION),
                (CHECKS,), "R26 получил другую версию модуля решения")
        data = AcceptedTargets(sources, key, {(*key, sid): row for sid, row in target_rows.items()})
        with TemporaryDirectory(prefix="r29-sol1-") as directory:
            journal, sent = checks.run_submission(data, decision, Path(directory) / "checked")
        order_rows = canonical_orders(sent)
        sealer = sources.module(R22)
        packet_rows = sealer.seal(({field: slot[field] for field in PACKAGE},), order_rows)
        sealer.verify(packet_rows, order_rows)
        orders, packets = table(order_rows, ORDERS), table(packet_rows, PACKETS)
        return dict(path=slot["path"], slot=slot["slot"], orders=orders, packets=packets,
                    orders_sha256=digest(orders), packets_sha256=digest(packets),
                    journal=table((dict(row, path=slot["path"], slot=slot["slot"], execution=slot["execution"])
                                   for row in journal), JOURNAL))
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        raise Refusal(status, getattr(error, "key", key), getattr(error, "strerror", str(error))) from None
