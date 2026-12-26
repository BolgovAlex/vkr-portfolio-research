"""Дневные движения кассы и отдельная проекция после отказа в резерве."""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction


def _date(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"invalid ISO date: {value}")
    return value


def amount(value):
    if isinstance(value, (float, bool)):
        raise ValueError("money requires exact input")
    return Fraction(value)


def usd(value):
    ratio = amount(value)
    sign = "-" if ratio < 0 else ""
    whole, remainder = divmod(abs(ratio.numerator), ratio.denominator)
    denominator = ratio.denominator
    for factor in (2, 5):
        while denominator % factor == 0:
            denominator //= factor
    if denominator != 1:
        raise ValueError("non-terminating USD amount")
    digits = []
    while remainder:
        digit, remainder = divmod(10 * remainder, ratio.denominator)
        digits.append(str(digit))
    return f"{sign}{whole}" + ("." + "".join(digits) if digits else "")


@dataclass(frozen=True)
class Reserve:
    key: str
    amount: Fraction


@dataclass(frozen=True)
class Sale:
    key: str
    amount: Fraction
    confirmed_date: str | None = None


@dataclass(frozen=True)
class Right:
    key: str
    amount: Fraction


@dataclass(frozen=True)
class Execution:
    packet: str
    buy_debit: Fraction
    sales: tuple[Sale, ...] = ()
    final: bool = True


@dataclass(frozen=True)
class Day:
    date: str
    reserves: tuple[Reserve, ...] = ()
    executions: tuple[Execution, ...] = ()
    accruals: tuple[Right, ...] = ()
    payouts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Balance:
    settled: Fraction
    reserved: Fraction
    sales_due: Fraction
    rights: Fraction

    @property
    def free(self):
        return self.settled - self.reserved

    @property
    def shortfall(self):
        return max(Fraction(0), -self.free)


@dataclass(frozen=True)
class Snapshot:
    settled: Fraction
    date: str | None = None
    reserves: tuple[Reserve, ...] = ()
    sales_due: tuple[Sale, ...] = ()
    rights: tuple[Right, ...] = ()
    packet_keys: tuple[str, ...] = ()
    sale_keys: tuple[str, ...] = ()
    right_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class Deficit:
    date: str
    free_before_request: Fraction
    requested_reserves: tuple[Reserve, ...]
    prior_reserve: Fraction
    sales_due: Fraction
    rights: Fraction
    shortfall: Fraction
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Movement:
    buy_debit: Fraction
    reserve_released: Fraction
    sale_added: Fraction


@dataclass(frozen=True)
class Daily:
    date: str
    status: str
    opening: Balance
    after_execution: Balance
    closing: Balance
    movement: Movement
    payout: Fraction


@dataclass(frozen=True)
class Flow:
    days: tuple[Daily, ...]
    last_funded: Snapshot
    first_deficit: Deficit | None

    @property
    def continuation(self):
        return self.last_funded if self.first_deficit is None else None


def _indexed(records, label):
    result = {}
    for item in records:
        if not item.key or item.key in result or amount(item.amount) < 0:
            raise ValueError(f"{label} invalid or repeated key: {item.key}")
        result[item.key] = item
    return result


class _Projection:
    def __init__(self, snapshot):
        self.settled = amount(snapshot.settled)
        self.reserves = {key: amount(item.amount) for key, item in _indexed(snapshot.reserves, "reserve").items()}
        self.sales = _indexed(snapshot.sales_due, "sale")
        self.rights = _indexed(snapshot.rights, "right")
        self.packet_keys = set(snapshot.packet_keys) | self.reserves.keys()
        self.sale_keys = set(snapshot.sale_keys) | self.sales.keys()
        self.right_keys = set(snapshot.right_keys) | self.rights.keys()
        if self.balance().shortfall:
            raise ValueError("opening snapshot is not funded")

    def balance(self, requested=Fraction(0)):
        return Balance(
            self.settled, sum(self.reserves.values(), requested),
            sum((amount(sale.amount) for sale in self.sales.values()), Fraction(0)),
            sum((amount(right.amount) for right in self.rights.values()), Fraction(0)),
        )

    def at_open(self, today):
        for key, sale in tuple(self.sales.items()):
            if sale.confirmed_date is not None and _date(sale.confirmed_date) <= today:
                self.settled += amount(sale.amount)
                del self.sales[key]
        return self.balance()

    def accrue(self, accruals):
        new = _indexed(accruals, "accrual")
        if new.keys() & self.right_keys:
            raise ValueError("right already accrued")
        self.rights.update(new)
        self.right_keys.update(new)

    def execute(self, executions, today):
        spent = released = proceeds = Fraction(0)
        seen = set()
        for execution in sorted(executions, key=lambda item: item.packet):
            key = execution.packet
            debit = amount(execution.buy_debit)
            if key in seen or key not in self.reserves or not 0 <= debit <= self.reserves[key]:
                raise ValueError(f"execution exceeds or repeats a reservation: {key}")
            seen.add(key)
            sales = _indexed(execution.sales, "sale")
            if sales.keys() & self.sale_keys:
                raise ValueError(f"sale already recorded: {key}")
            if any(s.confirmed_date is not None and _date(s.confirmed_date) <= today for s in sales.values()):
                raise ValueError(f"current sales are not spendable: {key}")
            self.sales.update(sales)
            self.sale_keys.update(sales)
            proceeds += sum((amount(s.amount) for s in sales.values()), Fraction(0))
            self.settled -= debit
            spent += debit
            self.reserves[key] -= debit
            if execution.final:
                released += self.reserves.pop(key)
        return Movement(spent, released, proceeds)

    def pay(self, payouts):
        keys = set(payouts)
        if len(keys) != len(payouts) or not keys <= self.rights.keys():
            raise ValueError("payout without a distinct open right")
        paid = sum((amount(self.rights.pop(key).amount) for key in sorted(keys)), Fraction(0))
        self.settled += paid
        return paid

    def snapshot(self, today):
        return Snapshot(
            settled=self.settled, date=today,
            reserves=tuple(Reserve(key, self.reserves[key]) for key in sorted(self.reserves)),
            sales_due=tuple(self.sales[key] for key in sorted(self.sales)),
            rights=tuple(self.rights[key] for key in sorted(self.rights)),
            packet_keys=tuple(sorted(self.packet_keys)),
            sale_keys=tuple(sorted(self.sale_keys)),
            right_keys=tuple(sorted(self.right_keys)),
        )


def _deficit(today, before, requests, closing):
    reasons = ["RESERVE_EXCEEDS_FREE_CASH"]
    if before.reserved:
        reasons.append("OUTSTANDING_RESERVATIONS")
    if before.sales_due:
        reasons.append("SALES_DUE_NOT_FREELY_AVAILABLE")
    if before.rights:
        reasons.append("OPEN_RIGHTS_NOT_FREELY_AVAILABLE")
    return Deficit(
        date=today, free_before_request=before.free,
        requested_reserves=tuple(requests[key] for key in sorted(requests)),
        prior_reserve=before.reserved, sales_due=before.sales_due, rights=before.rights,
        shortfall=closing.shortfall, reasons=tuple(reasons),
    )


def flow(initial: Snapshot, days) -> Flow:
    """Рассчитать закрытия. Снимки создаются только для полностью профинансированных дней."""
    working = _Projection(initial)
    last_funded, deficit = initial, None
    previous = _date(initial.date) if initial.date is not None else ""
    daily = []
    for day in sorted(days, key=lambda item: item.date):
        today = _date(day.date)
        if today <= previous:
            raise ValueError(f"day already processed or duplicated: {today}")
        previous = today
        opening = working.at_open(today)
        working.accrue(day.accruals)
        movement = working.execute(day.executions, today)
        after_execution = working.balance()
        payout = working.pay(day.payouts)
        pre_reservation = working.balance()

        requested = _indexed(day.reserves, "reservation")
        if requested.keys() & working.packet_keys:
            raise ValueError("packet already reserved")
        amounts = {key: amount(item.amount) for key, item in requested.items()}
        closing = working.balance(sum(amounts.values(), Fraction(0)))

        if deficit is not None:
            status = "PRO_FORMA"
        elif closing.shortfall:
            deficit = _deficit(today, pre_reservation, requested, closing)
            status = "STOP"
        else:
            status = "FUNDED"

        # После STOP эти остатки служат только для продолжения проекции
        working.reserves.update(amounts)
        working.packet_keys.update(amounts)
        if status == "FUNDED":
            last_funded = working.snapshot(today)
        daily.append(Daily(today, status, opening, after_execution, closing, movement, payout))

    return Flow(tuple(daily), last_funded, deficit)
