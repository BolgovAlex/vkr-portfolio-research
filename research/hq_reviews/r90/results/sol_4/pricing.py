"""Чистая сверка отметок, номиналов и подписанных изменений количества"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from data import ZERO, Period, Trade


@dataclass(frozen=True)
class Mark:
    exit_x: Fraction | None
    entry_e: Fraction | None
    in_old_panel: bool
    in_new_panel: bool

    @property
    def source(self) -> str:
        if self.exit_x is not None and self.entry_e is not None:
            return "X_AND_E" if self.exit_x == self.entry_e else "CONFLICT"
        if self.exit_x is not None:
            return "X_ONLY"
        if self.entry_e is not None:
            return "E_ONLY"
        return "EMPTY_PRICE" if self.in_old_panel or self.in_new_panel else "OUTSIDE_PANELS"

    @property
    def value(self) -> Fraction | None:
        if self.source == "CONFLICT":
            return None
        return self.exit_x if self.exit_x is not None else self.entry_e


UNLISTED = Mark(None, None, False, False)


def boundary(left: Period | None, right: Period | None) -> dict[str, Mark]:
    if left is not None and right is not None and (
        left.key.year != right.key.year or left.key.period + 1 != right.key.period
        or left.key.end != right.key.start
    ):
        raise ValueError("Отметки можно сопоставлять только на одной сессии соседних периодов")
    old = left.positions if left else {}
    new = right.positions if right else {}
    return {
        security: Mark(
            old[security].exit if security in old else None,
            new[security].entry if security in new else None,
            security in old, security in new,
        )
        for security in sorted(old.keys() | new.keys())
    }


@dataclass(frozen=True)
class Value:
    known: Fraction
    missing: tuple[str, ...]
    conflicts: tuple[str, ...]

    @property
    def total(self) -> Fraction | None:
        return None if self.missing or self.conflicts else self.known

    @property
    def status(self) -> str:
        if self.conflicts:
            return "STOP"
        return "UNKNOWN" if self.missing else "KNOWN"


def value(quantities: dict[str, int], marks: dict[str, Fraction | None], conflicts=()) -> Value:
    known = ZERO
    missing, conflicting = [], []
    for security, quantity in sorted(quantities.items()):
        if quantity == 0:
            continue
        if security in conflicts:
            conflicting.append(security)
        elif (mark := marks.get(security)) is not None:
            known += quantity * mark
        else:
            missing.append(security)
    return Value(known, tuple(missing), tuple(conflicting))


@dataclass(frozen=True)
class FillCheck:
    trade: Trade
    mark: Mark
    status: str
    reason: str

    @property
    def difference(self) -> Fraction | None:
        if self.trade.present and self.trade.price is not None and self.mark.value is not None:
            return self.trade.price - self.mark.value
        return None

    @property
    def contribution(self) -> Fraction | None:
        difference = self.difference
        if difference is not None and self.trade.filled is not None:
            return -self.trade.filled * difference
        return None


def compare_trade(trade: Trade, mark: Mark) -> FillCheck:
    if mark.source == "CONFLICT":
        return FillCheck(trade, mark, "STOP", "X_E_CONFLICT")
    if not trade.present:
        status = "STOP" if trade.outcome == "STOP" else "UNKNOWN"
        return FillCheck(trade, mark, status, "ARCHIVE_FILL_ABSENT")
    if trade.price is None:
        return FillCheck(trade, mark, "UNKNOWN", "ARCHIVE_PRICE_MISSING")
    if mark.value is None:
        return FillCheck(trade, mark, "UNKNOWN", mark.source)
    return FillCheck(trade, mark, "MATCH" if trade.price == mark.value else "DIFFERENT", "")


@dataclass(frozen=True)
class Batch:
    rows: tuple[FillCheck, ...]
    available: bool

    @property
    def fills(self) -> tuple[FillCheck, ...]:
        return tuple(row for row in self.rows if row.trade.present)

    @property
    def fee(self) -> Fraction | None:
        fees = [row.trade.fee for row in self.fills]
        return sum((f for f in fees if f is not None), ZERO) if self.available and None not in fees else None

    def gross(self, side: str) -> Fraction | None:
        amounts = [row.trade.nominal for row in self.fills if row.trade.side == side]
        return sum((p for p in amounts if p is not None), ZERO) if self.available and None not in amounts else None

    @property
    def contributions_known(self) -> Fraction:
        return sum((effect for row in self.fills if (effect := row.contribution) is not None), ZERO)

    @property
    def contributions_total(self) -> Fraction | None:
        if not self.available or any(row.contribution is None for row in self.fills):
            return None
        return self.contributions_known

    @property
    def comparison_status(self) -> str:
        if not self.available:
            return "UNKNOWN_NO_BATCH"
        stats = Counter(row.status for row in self.fills)
        if any(row.status == "STOP" for row in self.rows):
            return "STOP"
        if not self.fills:
            return "UNKNOWN_NO_FILL"
        if stats["UNKNOWN"]:
            return "PARTIAL"
        return "DIFFERENT" if stats["DIFFERENT"] else "MATCH"

    def after(self, before: dict[str, int]) -> dict[str, int] | None:
        if not self.available or any(row.trade.filled is None for row in self.fills):
            return None
        quantities = dict(before)
        for row in self.fills:
            trade = row.trade
            assert trade.filled is not None
            quantities[trade.security] = quantities.get(trade.security, 0) + trade.filled
        if min(quantities.values(), default=0) < 0:
            raise ValueError("Архивная партия дает отрицательный остаток")
        return {security: q for security, q in quantities.items() if q > 0}


def batch(trades: tuple[Trade, ...] | None, marks: dict[str, Mark]) -> Batch:
    rows = tuple(compare_trade(trade, marks.get(trade.security, UNLISTED)) for trade in trades or ())
    return Batch(rows, trades is not None)


def reverse_mark(after: Fraction, buy: Fraction | None, sell: Fraction | None) -> Fraction | None:
    if buy is None or sell is None:
        return None
    return after - buy + sell
