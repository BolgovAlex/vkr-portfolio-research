"""Независимая сверка сумм и кассовой отсечки над фиксированными заявками"""

from dataclasses import dataclass, replace
from fractions import Fraction


CENT_MICRO = 10_000
FEE_PER_CENT = 3
USD_MICRO = 1_000_000
BP = 10_000
PRICE_REF = "separate/exact"


@dataclass(frozen=True)
class Order:
    security_id: str
    held: int
    change: int
    limit_cents: int
    required_exit: bool

    @property
    def buy_reserve(self) -> int:
        return max(0, self.change) * self.limit_cents * (CENT_MICRO + FEE_PER_CENT)

    def wire(self) -> dict:
        return dict(security_id=self.security_id, held=self.held, change=self.change,
                    limit_cents=self.limit_cents, required_exit=self.required_exit)


def bid_ask_limit(mark: int, change: int) -> int:
    """Направленное округление лимита до целого цента по правилу R83"""
    if change > 0:
        return 105 * mark // 100
    if change < 0:
        return -(-95 * mark // 100)
    raise ValueError("лимит нужен только для ненулевой заявки")


def target_orders(request: dict, targets: dict) -> tuple[Order, ...]:
    held = request["account"]["stock"]
    active = set(request["active"])
    order = [*request["active"], *sorted(held.keys() - active)]
    if targets.keys() != set(order):
        raise ValueError("цели не покрывают активных и обязательные выходы")
    orders = []
    for sid in order:
        old, target = held.get(sid, 0), targets[sid]["shares"]
        required_exit = sid not in active
        if required_exit and (target != 0 or old <= 0):
            raise ValueError(f"{sid} - обязательный выход требует нулевой цели")
        change = target - old
        if change:
            orders.append(Order(sid, old, change, bid_ask_limit(request["marks_cents"][sid], change), required_exit))
    return tuple(orders)


def reserve(orders: tuple[Order, ...]) -> int:
    return sum(row.buy_reserve for row in orders)


def cash_cut(orders: tuple[Order, ...], cash_micro: int) -> tuple[Order, ...]:
    """Применить только правило отсечки к прежней заявке и заданной кассе"""
    if type(cash_micro) is not int or cash_micro < 0:
        raise ValueError("ожидается неотрицательная целая касса")
    required = reserve(orders)
    if cash_micro >= required:
        return orders
    sent = []
    for row in orders:
        change = row.change * cash_micro // required if row.change > 0 else row.change
        if change:
            sent.append(replace(row, change=change))
    return tuple(sent)


def cash_boundary(orders: tuple[Order, ...]) -> tuple[tuple[int, tuple[Order, ...]], ...]:
    required = reserve(orders)
    points = (required, required - 1) if required else (0,)
    return tuple((cash, cash_cut(orders, cash)) for cash in points)


@dataclass(frozen=True)
class CashCosts:
    at_signal_micro: int
    at_limit_micro: int
    fees_micro: int
    saved_by_cent_floor_micro: Fraction

    @property
    def premium_micro(self) -> int:
        return self.at_limit_micro - self.at_signal_micro

    @property
    def reserve_micro(self) -> int:
        return self.at_limit_micro + self.fees_micro


def buy_costs(orders: tuple[Order, ...], marks: dict[str, int]) -> CashCosts:
    signal = limit = fees = 0
    saving = Fraction(0)
    for row in orders:
        q = row.change
        if q <= 0:
            continue
        mark = marks[row.security_id]
        signal += q * mark * CENT_MICRO
        limit += q * row.limit_cents * CENT_MICRO
        fees += q * row.limit_cents * FEE_PER_CENT
        remainder = Fraction(105 * mark, 100) - row.limit_cents
        saving += q * remainder * (CENT_MICRO + FEE_PER_CENT)
    return CashCosts(signal, limit, fees, saving)


@dataclass(frozen=True)
class Lot:
    security_id: str
    held: int
    mark: int
    continuous: Fraction
    target: int
    desired: Order | None
    sent: Order | None

    @property
    def ideal_micro(self) -> Fraction:
        return self.continuous * self.mark * CENT_MICRO

    @property
    def rounding_loss_micro(self) -> Fraction:
        return self.ideal_micro - self.target * self.mark * CENT_MICRO


@dataclass(frozen=True)
class Measurements:
    desired: tuple[Order, ...]
    sent: tuple[Order, ...]
    lots: tuple[Lot, ...]
    desired_costs: CashCosts
    sent_costs: CashCosts

    @property
    def ideal_micro(self) -> Fraction:
        return sum((lot.ideal_micro for lot in self.lots), start=Fraction(0))

    @property
    def rounding_loss_micro(self) -> Fraction:
        return sum((lot.rounding_loss_micro for lot in self.lots), start=Fraction(0))


def measure(request: dict, answer: dict, packet: dict) -> Measurements:
    targets, marks = answer["targets"], request["marks_cents"]
    proof = answer["proof"][PRICE_REF]["positions"]
    held = request["account"]["stock"]
    desired = target_orders(request, targets)
    sent = cash_cut(desired, request["account"]["cash_micro"])
    generated = dict(status="OK", orders=[order.wire() for order in sent], reserve_micro=reserve(sent))
    if packet != generated:
        raise ValueError("подача R83 или резерв расходятся с независимым денежным расчетом")
    desired_map = {row.security_id: row for row in desired}
    sent_map = {row.security_id: row for row in sent}
    lots = tuple(Lot(sid, held.get(sid, 0), marks[sid], Fraction(proof[sid]["lot"]), target["shares"],
                     desired_map.get(sid), sent_map.get(sid)) for sid, target in targets.items())
    if any(not 0 <= lot.rounding_loss_micro < lot.mark * CENT_MICRO for lot in lots):
        raise ValueError("денежная потеря не соответствует округлению вниз менее одной акции")
    desired_costs, sent_costs = buy_costs(desired, marks), buy_costs(sent, marks)
    cash = request["account"]["cash_micro"]
    if sent_costs.reserve_micro != packet["reserve_micro"] or sent_costs.reserve_micro > cash:
        raise ValueError("резерв превышает свободную кассу или расходится с подачей R83")
    return Measurements(desired, sent, lots, desired_costs, sent_costs)
