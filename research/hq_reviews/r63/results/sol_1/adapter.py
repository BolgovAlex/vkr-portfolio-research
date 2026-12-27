"""Равные вложения после комиссии и контроль хранения денег"""

from collections import Counter
from datetime import date
from fractions import Fraction as F
from typing import Any, NamedTuple


CENT_MICRO = 10_000
FEE_BP = 3
FEE = F(FEE_BP, 10_000)
STOCK_FRACTION = {"E": F(4, 5), "C": F(0)}
ACTIVE_COUNT = 16
REQUEST_FIELDS = {"model", "signal", "active", "marks_cents", "account"}
ACCOUNT_FIELDS = {"model", "date", "cash_micro", "unsettled", "rights", "stock", "marks_cents", "nav_micro"}


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def object_value(raw, key) -> dict[str, Any]:
    require(isinstance(raw, dict), key, "ожидается словарь")
    return raw


def read_fields(raw, expected, key, *, exact=False):
    raw = object_value(raw, key)
    missing = expected - raw.keys()
    if exact:
        require(raw.keys() <= expected, key, "лишнее поле")
    if missing:
        raise Refusal("UNKNOWN", f"{key}/{min(missing)}", "нет обязательного поля")
    return raw


def iso_day(raw, key) -> str:
    require(raw is not None and raw != "UNKNOWN", key, "нет даты", "UNKNOWN")
    if isinstance(raw, str):
        try:
            if date.fromisoformat(raw).isoformat() == raw:
                return raw
        except ValueError:
            pass
    raise Refusal("STOP", key, "ожидается дата YYYY-MM-DD")


def integer(raw, key, minimum=0) -> int:
    require(raw is not None and raw != "UNKNOWN", key, "нет необходимого значения", "UNKNOWN")
    if type(raw) is not int or raw < minimum:
        raise Refusal("STOP", key, f"ожидается целое число от {minimum}")
    return raw


def ids_dict(raw, key):
    raw = object_value(raw, key)
    require(all(isinstance(sid, str) and sid for sid in raw), key, "нет идентификатора выпуска")
    return raw


def same_ids(raw, expected, key):
    extra = raw.keys() - expected
    missing = expected - raw.keys()
    if extra:
        raise Refusal("STOP", f"{key}/{min(extra)}", "лишний выпуск")
    if missing:
        raise Refusal("UNKNOWN", f"{key}/{min(missing)}", "нет строки выпуска")


def open_amount(raw, signal, term, key):
    require(isinstance(raw, list), key, "ожидается список денежных требований")
    seen, total = set(), 0
    for row in raw:
        row = read_fields(row, {"security_id", "origin", term, "amount_micro"}, key)
        sid = row["security_id"]
        require(isinstance(sid, str) and sid, key, "требование без выпуска")
        origin = iso_day(row["origin"], f"{key}/{sid}/origin")
        item = f"{key}/{sid}/{origin}"
        require(origin <= signal and (sid, origin) not in seen, item, "будущая дата или повтор требования")
        seen.add((sid, origin))
        if term != "release" or row[term] is not None:
            due = iso_day(row[term], f"{item}/{term}")
            require(due > origin or (term == "planned" and due == origin), item,
                    "срок расходится с датой возникновения")
        total += integer(row["amount_micro"], f"{item}/amount_micro")
    return total


class State(NamedTuple):
    model: str
    active: frozenset[str]
    marks: dict[str, int]
    stock: dict[str, int]
    nav: int
    cash: int
    unsettled: int
    rights: int


def read_request(request) -> State:
    request = read_fields(request, REQUEST_FIELDS, "request", exact=True)
    model = request["model"]
    require(isinstance(model, str) and model in STOCK_FRACTION, "request/model", "ожидается E или C")
    signal = iso_day(request["signal"], "request/signal")
    active = request["active"]
    require(isinstance(active, list) and all(isinstance(sid, str) and sid for sid in active),
            "request/active", "ожидается список идентификаторов")
    require(len(active) == len(set(active)) and len(active) <= ACTIVE_COUNT,
            "request/active", "повтор выпуска или избыток активных выпусков")
    require(len(active) == ACTIVE_COUNT, "request/active", "не хватает активных выпусков", "UNKNOWN")

    key = "request/account"
    account = read_fields(request["account"], ACCOUNT_FIELDS, key)
    require(account["model"] == model and account["date"] == signal, key, "счет другой книги или даты")
    stock = ids_dict(account["stock"], f"{key}/stock")
    own_marks = ids_dict(account["marks_cents"], f"{key}/marks_cents")
    require(own_marks.keys() == stock.keys(), f"{key}/marks_cents", "наборы позиций и отметок не совпадают")

    marks = ids_dict(request["marks_cents"], "request/marks_cents")
    active = frozenset(active)
    same_ids(marks, active | stock.keys(), "request/marks_cents")
    for sid, cents in sorted(marks.items()):
        integer(cents, f"request/marks_cents/{sid}", 1)
    equity = 0
    for sid, quantity in sorted(stock.items()):
        held = integer(quantity, f"{key}/stock/{sid}", 1)
        cents = integer(own_marks[sid], f"{key}/marks_cents/{sid}", 1)
        require(cents == marks[sid], f"{key}/marks_cents/{sid}", "разные отметки счета и сигнала")
        equity += held * cents * CENT_MICRO

    cash = integer(account["cash_micro"], f"{key}/cash_micro")
    nav = integer(account["nav_micro"], f"{key}/nav_micro", 1)
    unsettled = open_amount(account["unsettled"], signal, "release", f"{key}/unsettled")
    rights = open_amount(account["rights"], signal, "planned", f"{key}/rights")
    require(nav == cash + unsettled + rights + equity, f"{key}/nav_micro", "NAV расходится с четырьмя компонентами")
    return State(model, active, marks, stock, nav, cash, unsettled, rights)


def capital_ratio(current, exit_fraction, stock_fraction):
    """Решить уравнение на отрезках с постоянными знаками оборота"""
    k = stock_fraction / ACTIVE_COUNT
    intercept = exit_fraction + sum(current)
    if k == 0:
        return 1 - FEE * intercept
    slope = -stock_fraction
    breakpoints = Counter(value / k for value in current if value <= k)
    breakpoints.setdefault(F(1), 0)
    for boundary, count in sorted(breakpoints.items()):
        capital = (1 - FEE * intercept) / (1 + FEE * slope)
        if capital <= boundary:
            return capital
        slope_change = 2 * k * count
        intercept -= slope_change * boundary
        slope += slope_change
    raise Refusal("STOP", "capital_ratio", "решение за пределами доказанного отрезка")


def true_turnover(current, exit_fraction, stock_fraction, capital):
    per_issue = stock_fraction * capital / ACTIVE_COUNT
    return exit_fraction + sum(abs(per_issue - old) for old in current)


def limit_cents(price_cents, change):
    if change > 0:
        return 105 * price_cents // 100
    return (95 * price_cents + 99) // 100


def reserve(orders):
    return sum(row["change"] * row["limit_cents"] * (CENT_MICRO + FEE_BP)
               for row in orders if row["change"] > 0)


def share_targets(state, weight):
    targets, cells = {}, {}
    for sid, cents in sorted(state.marks.items()):
        exact = weight * state.nav / (cents * CENT_MICRO) if sid in state.active else F(0)
        shares = exact.numerator // exact.denominator
        held = state.stock.get(sid, 0)
        targets[sid] = dict(shares=shares, rule="HOLD" if held > 0 and shares == held else "CELL")
        cells[sid] = str(exact)
    return targets, cells


def package(state, targets):
    raw = []
    for sid, target in targets.items():
        held = state.stock.get(sid, 0)
        change = target["shares"] - held
        if change:
            raw.append(dict(security_id=sid, held=held, change=change, limit_cents=limit_cents(state.marks[sid], change),
                            required_exit=sid not in state.active))
    before = reserve(raw)
    scale = F(state.cash, before) if before > state.cash else F(1)
    orders = []
    for row in raw:
        raw_change = row["change"]
        change = raw_change if raw_change < 0 else raw_change * scale.numerator // scale.denominator
        if change:
            orders.append({**row, "change": change})
    required = reserve(orders)
    require(required <= state.cash, "reserve_micro", "резерв выше свободной кассы")
    return orders, required, before, scale


def decide(request: object) -> dict[str, Any]:
    """Принять решение только по собственному счету и отметкам сигнала"""
    try:
        state = read_request(request)
        held_value = {sid: shares * state.marks[sid] * CENT_MICRO for sid, shares in state.stock.items()}
        current = [F(held_value.get(sid, 0), state.nav) for sid in sorted(state.active)]
        exit_fraction = F(sum(value for sid, value in held_value.items() if sid not in state.active), state.nav)
        stock_fraction = STOCK_FRACTION[state.model]
        capital = capital_ratio(current, exit_fraction, stock_fraction)
        turnover = true_turnover(current, exit_fraction, stock_fraction, capital)
        require(0 < capital <= 1 and capital == 1 - FEE * turnover, "capital_ratio", "не сходится формула капитала")

        weight = stock_fraction * capital / ACTIVE_COUNT
        targets, cells = share_targets(state, weight)
        orders, reserved, raw_reserve, cash_scale = package(state, targets)
        evidence = dict(
            capital_ratio=str(capital), turnover_ratio=str(turnover), target_weight_from_nav=str(weight),
            exit_value_ratio=str(exit_fraction),
            buys_continuous=sum(old < weight for old in current),
            trims_continuous=sum(old > weight for old in current),
            touches_continuous=sum(old == weight for old in current),
            target_cells_shares=cells, cash_micro=state.cash, unsettled_micro=state.unsettled,
            rights_micro=state.rights, reserve_before_cash_cut_micro=raw_reserve, buy_cash_factor=str(cash_scale),
        )
        return dict(status="OK", targets=targets, orders=orders, reserve_micro=reserved, evidence=evidence)
    except Refusal as error:
        return dict(status=error.status, issues=[dict(key=error.key, reason=error.reason)])
