"""Учет целых лотов и себестоимости по FIFO."""

from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal(0)


@dataclass
class Lot:
    quantity: Decimal
    basis: Decimal


class Fifo:
    def __init__(self):
        self.lots = defaultdict(deque)
        self.cost_added = ZERO
        self.cost_sold = ZERO

    def holdings(self):
        return {
            key: sum((lot.quantity for lot in lots), ZERO)
            for key, lots in self.lots.items() if lots
        }

    def split(self, key, ratio):
        if ratio <= 0:
            raise ValueError("Некорректное соотношение сплита")
        for lot in self.lots[key]:
            lot.quantity *= ratio

    def fill(self, key, quantity, price, fee):
        if not quantity or price <= 0 or fee < 0:
            raise ValueError("Некорректная сделка для FIFO")
        if quantity > 0:
            basis = quantity * price + fee
            self.lots[key].append(Lot(quantity, basis))
            self.cost_added += basis
            return ZERO
        pending = -quantity
        lots = self.lots[key]
        if sum((lot.quantity for lot in lots), ZERO) < pending:
            raise ValueError(f"Продажа превышает остаток {key}")
        basis = ZERO
        while pending:
            lot = lots[0]
            if pending >= lot.quantity:
                pending -= lot.quantity
                basis += lots.popleft().basis
            else:
                part = lot.basis * pending / lot.quantity
                basis += part
                lot.basis -= part
                lot.quantity -= pending
                pending = ZERO
        self.cost_sold += basis
        return -quantity * price - fee - basis

    def open_basis(self):
        return sum((lot.basis for lots in self.lots.values() for lot in lots), ZERO)

