"""Выбор пакета заявок по общей матрице месячных сценариев."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation, localcontext
from typing import NamedTuple


Number = Decimal | int | float | str
AssetId = str | int
RawOrder = tuple[AssetId, Number, Number]
ZERO = Decimal(0)
ONE = Decimal(1)
LOSS_LIMIT = Decimal('0.10')
ALPHA = Decimal('0.05')
PROBABILITY_SUM_TOLERANCE = Decimal('1e-12')


class Order(NamedTuple):
    id: AssetId
    quantity: int
    limit: Decimal


@dataclass(frozen=True)
class Package:
    name: str
    orders: tuple[Order, ...]
    submitted_notional: Decimal
    upper_loss_probability: Decimal
    expected_log_gross: Decimal
    worst_terminal_nav: tuple[Decimal, ...]
    full_fill_terminal_nav: tuple[Decimal, ...]

    @property
    def passes_risk_limit(self) -> bool:
        return self.upper_loss_probability <= ALPHA


@dataclass(frozen=True)
class Decision:
    selected: Package
    risk_breach: bool
    packages: tuple[Package, ...]
    rejected: tuple[tuple[str, str], ...]


def _decimal(value: Number, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f'{field}: ожидается конечное число') from error
    if not number.is_finite():
        raise ValueError(f'{field}: ожидается конечное число')
    return number


def _lots(value: Number, field: str) -> int:
    number = _decimal(value, field)
    if number != number.to_integral_value():
        raise ValueError(f'{field}: ожидается целое число лотов')
    return int(number)


def _normalize_orders(base_orders: Sequence[RawOrder], index: dict[AssetId, int]) -> tuple[Order, ...]:
    orders = []
    for asset_id, signed_quantity, raw_limit in base_orders:
        if asset_id not in index:
            raise ValueError(f'base_orders: неизвестная бумага {asset_id!r}')
        quantity = _lots(signed_quantity, 'base_orders.quantity')
        limit = _decimal(raw_limit, 'base_orders.limit')
        if limit <= ZERO:
            raise ValueError('base_orders.limit: ожидается положительная цена')
        if quantity:
            orders.append(Order(asset_id, quantity, limit))
    return tuple(orders)


def _candidates(orders: tuple[Order, ...], index: dict[AssetId, int]):
    half_buys = []
    for order in orders:
        if order.quantity < 0:
            half_buys.append(order)
        elif order.quantity >= 2:
            half_buys.append(Order(order.id, order.quantity // 2, order.limit))

    sales = tuple(order for order in orders if order.quantity < 0)
    seen: set[tuple[Order, ...]] = {()}
    for name, package in (('base', orders), ('half_buys', tuple(half_buys)), ('sales_only', sales)):
        key = tuple(sorted(package, key=lambda order: (index[order.id], order.quantity, order.limit)))
        if key not in seen:
            seen.add(key)
            yield name, package
    yield 'hold', ()


def _coverage(orders: tuple[Order, ...], index: dict[AssetId, int], held: tuple[int, ...],
              cash: Decimal, fee: Decimal) -> str | None:
    buy_cost = ZERO
    sold = [0] * len(held)
    for order in orders:
        if order.quantity > 0:
            buy_cost += order.quantity * order.limit * (ONE + fee)
        else:
            sold[index[order.id]] -= order.quantity
    if any(quantity > position for quantity, position in zip(sold, held, strict=True)):
        return 'insufficient_holdings'
    if buy_cost > cash:
        return 'insufficient_cash'
    return None


def _objective_adjustment(orders, index, prices, fee, slippage):
    adjustment = ZERO
    for order in orders:
        mark = prices[index[order.id]]
        if order.quantity > 0:
            price = min(order.limit, mark * (ONE + slippage))
        else:
            price = max(order.limit, mark * (ONE - slippage))
        adjustment += (order.limit - price) * (order.quantity + abs(order.quantity) * fee)
    return adjustment


def _evaluate(name, orders, index, marked_scenarios, probabilities, total_probability, nav, fee,
              objective_adjustment) -> Package:
    indexed_orders = [(index[order.id], order) for order in orders]
    full = []
    worst = []
    for hold_nav, terminal_marks in marked_scenarios:
        contributions = [
            order.quantity * (terminal_marks[asset] - order.limit) - abs(order.quantity) * order.limit * fee
            for asset, order in indexed_orders
        ]
        full_fill_at_limit = hold_nav + sum(contributions, ZERO)
        full.append(full_fill_at_limit + objective_adjustment if objective_adjustment else full_fill_at_limit)
        worst.append(hold_nav + sum((min(ZERO, value) for value in contributions), ZERO))

    cutoff = nav * (ONE - LOSS_LIMIT)
    loss_mass = sum((p for p, value in zip(probabilities, worst, strict=True) if value < cutoff), ZERO)
    weighted_log = ZERO
    for probability, value in zip(probabilities, full, strict=True):
        if probability == ZERO:
            continue
        if value <= ZERO:
            weighted_log = Decimal('-Infinity')
            break
        weighted_log += probability * (value / nav).ln()
    return Package(
        name=name,
        orders=orders,
        submitted_notional=sum((abs(order.quantity) * order.limit for order in orders), ZERO),
        upper_loss_probability=loss_mass / total_probability,
        expected_log_gross=weighted_log / total_probability,
        worst_terminal_nav=tuple(worst),
        full_fill_terminal_nav=tuple(full),
    )


def _choose(packages: tuple[Package, ...], rejected: tuple[tuple[str, str], ...]) -> Decision:
    passing = [package for package in packages if package.passes_risk_limit]
    if passing:
        selected = min(passing, key=lambda p: (-p.expected_log_gross, p.submitted_notional, p.name))
    else:
        selected = min(packages, key=lambda p: (p.upper_loss_probability, p.submitted_notional, p.name))
    return Decision(selected, not passing, packages, rejected)


def choose_order_package(
    names: Sequence[AssetId],
    scenario_returns: Sequence[Sequence[Number]],
    probabilities: Sequence[Number],
    held: Sequence[Number],
    marks: Sequence[Number],
    nav: Number,
    cash: Number,
    fee: Number,
    base_orders: Sequence[RawOrder],
    *,
    objective_slippage_bps: Number | None = None,
) -> Decision:
    """Оценить допустимые пакеты и выбрать один на общем месячном распределении."""
    index = {name: position for position, name in enumerate(names)}
    if len(index) != len(names) or len(held) != len(names) or len(marks) != len(names):
        raise ValueError('names должны быть уникальны, held и marks должны иметь тот же порядок и размер')
    with localcontext(Context(prec=50)):
        capital = _decimal(nav, 'nav')
        free_cash = _decimal(cash, 'cash')
        fee_rate = _decimal(fee, 'fee')
        positions = tuple(_lots(value, 'held') for value in held)
        prices = tuple(_decimal(value, 'marks') for value in marks)
        if capital <= ZERO or free_cash < ZERO or any(price <= ZERO for price in prices):
            raise ValueError('nav и marks должны быть положительными, cash неотрицательным')
        if not ZERO <= fee_rate <= ONE or any(quantity < 0 for quantity in positions):
            raise ValueError('fee должен быть в диапазоне от 0 до 1, held должен быть неотрицательным')
        slippage = None
        if objective_slippage_bps is not None:
            slippage = _decimal(objective_slippage_bps, 'objective_slippage_bps') / 10000
            if slippage < ZERO:
                raise ValueError('objective_slippage_bps должен быть неотрицательным')

        weights = tuple(_decimal(value, 'probabilities') for value in probabilities)
        total_probability = sum(weights, ZERO)
        if any(value < ZERO for value in weights) or abs(total_probability - ONE) > PROBABILITY_SUM_TOLERANCE:
            raise ValueError('probabilities должны быть неотрицательными и давать в сумме 1')

        marked_scenarios = []
        for row in scenario_returns:
            returns = tuple(_decimal(value, 'scenario_returns') for value in row)
            if len(returns) != len(names) or any(value < -ONE for value in returns):
                raise ValueError('в каждой строке scenario_returns нужны доходности всех names от -1')
            changes = tuple(price * value for price, value in zip(prices, returns, strict=True))
            hold_nav = capital + sum((q * change for q, change in zip(positions, changes, strict=True)), ZERO)
            terminal_marks = tuple(price + change for price, change in zip(prices, changes, strict=True))
            marked_scenarios.append((hold_nav, terminal_marks))
        if len(marked_scenarios) != len(weights):
            raise ValueError('число строк scenario_returns должно совпадать с числом probabilities')

        packages = []
        rejected = []
        for name, orders in _candidates(_normalize_orders(base_orders, index), index):
            reason = _coverage(orders, index, positions, free_cash, fee_rate)
            if reason:
                rejected.append((name, reason))
                continue
            objective_adjustment = ZERO if slippage is None else _objective_adjustment(
                orders, index, prices, fee_rate, slippage,
            )
            packages.append(_evaluate(
                name, orders, index, marked_scenarios, weights, total_probability, capital, fee_rate,
                objective_adjustment,
            ))
        return _choose(tuple(packages), tuple(rejected))
