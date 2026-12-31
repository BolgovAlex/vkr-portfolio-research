"""Механический пересчет сохраненных долей с собственными остатками"""

from dataclasses import dataclass, field
from math import fsum, isfinite

from r132 import feed


START_NAV = 100_000.0
HORIZONS = {"2019-06-28": ("strict", 270), "2021-12-31": ("flat", 300)}
PAIRS = (("B", "H"), ("M", "H"), ("E", "H"), ("B", "M"), ("B", "E"), ("M", "E"))
ROOT_TOL = 1e-12
WEIGHT_TOL = 1e-10
NAV_TOL = 1e-9
TIE_BP = 0.0001

TOTAL_FIELDS = (
    "buys_usd", "sells_usd", "turnover_nav", "commission_usd", "slippage_usd",
    "cost_usd", "entry_cost_usd", "cash_exit_cost_usd",
)
CHECK_FIELDS = ("a_residual", "control_nav_relative", "control_weight_absolute", "nav_balance_relative")


@dataclass(frozen=True)
class Case:
    key: str
    fee: float
    bp: int


CONTROL = Case("FEE_3_S0", feed.FEE, 0)
FREE = Case("FREE", 0.0, 0)
GRID = (CONTROL, *(Case(f"FEE_3_S{bp}", feed.FEE, bp) for bp in feed.BPS if bp))
CASES = (*GRID, FREE)


@dataclass
class Account:
    nav: float = START_NAV
    positions: dict = field(default_factory=dict)
    peak: float = START_NAV
    drawdown: float = 0.0
    months: int = 0
    substitutions: int = 0
    first_flat: str = ""
    cash_months: int = 0
    entries: int = 0
    cash_exits: int = 0
    carried_cost_usd: float = 0.0
    totals: dict = field(default_factory=lambda: dict.fromkeys(TOTAL_FIELDS, 0.0))
    checks: dict = field(default_factory=lambda: dict.fromkeys(CHECK_FIELDS, 0.0))
    status: str = "OK"
    reason: str = ""


class Stop(ValueError):
    """Безопасный для публикации код нарушения условий расчета"""


def required(condition, reason):
    if not condition:
        raise Stop(reason)


def relative_error(value, expected):
    return abs(value - expected) / abs(expected)


def plan_point(job, order, account, case):
    """Подготовить цель и провести проверки без последующей оценки"""
    try:
        point = feed.fixed(job, order, account.positions, fee=case.fee, slip_bp=case.bp)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise Stop("FIXED_INVALID") from None

    x, a, buys, sells = (point[k] for k in ("x", "A", "buys", "sells"))
    s = case.bp / 10_000
    purchase_rate = s + case.fee * (1 + s)
    sales_rate = s + case.fee * (1 - s)
    direct_cost = fsum((purchase_rate * buys, sales_rate * sells))
    residual = abs(a - (1 - direct_cost))
    required(0 < a <= 1 and residual <= ROOT_TOL, "A_EQUATION")
    required(
        abs(point["commission"] - case.fee * ((1 + s) * buys + (1 - s) * sells)) <= ROOT_TOL
        and abs(point["slippage"] - s * (buys + sells)) <= ROOT_TOL
        and abs(point["cost"] - direct_cost) <= ROOT_TOL
        and abs(point["turnover"] - (buys + sells)) <= ROOT_TOL
        and abs((buys - sells) - (fsum(x) - fsum(account.positions.values()))) <= WEIGHT_TOL,
        "ORDER_COST_OR_TURNOVER",
    )
    old_stock = fsum(account.positions.values())
    if not job["ready"]:
        required(not x and buys == 0 and abs(sells - old_stock) <= WEIGHT_TOL, "CASH_EXIT")
    if old_stock == 0:
        required(sells == 0 and abs(buys - fsum(x)) <= WEIGHT_TOL, "ENTRY_FROM_CASH")
    nav_error = 0.0
    weight_error = 0.0
    if case == CONTROL:
        nav_error = relative_error(account.nav, order["nav"])
        weight_error = max((abs(a - b) for a, b in zip(x, order["x"], strict=True)), default=0.0)
        required(nav_error <= NAV_TOL, "CONTROL_OPENING_NAV")
        required(weight_error <= WEIGHT_TOL, "CONTROL_TARGET")
        required(
            abs(point["turnover"] - order["turnover"]) <= WEIGHT_TOL
            and abs(point["commission"] - order["fee"]) <= ROOT_TOL,
            "CONTROL_TURNOVER_OR_FEE",
        )
        expected_prior = "FLAT" if account.substitutions else "STRICT"
        required(order["prior"] == expected_prior, "CONTROL_OPENING_STATUS")

    return point, {
        "a_residual": residual,
        "control_nav_relative": nav_error,
        "control_weight_absolute": weight_error,
    }


def close_month(account, job, point, returns, checks, witness=None):
    """Проверить закрытие и обновить только собственное состояние"""
    try:
        result = feed.settle(job, point, account.nav, returns, missing=0)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise Stop("SETTLE_INVALID") from None

    old_nav, nav, positions = account.nav, result["nav"], result["positions"]
    multiplier, a = result["multiplier"], point["A"]
    unknown = sum(x > 0 and r is None for x, r in zip(point["x"], returns, strict=True))
    required((result["missing_weight"] > 0) == bool(unknown), "MISSING_WEIGHT")
    required(
        nav > 0 and set(positions) == set(job["keys"])
        and all(isfinite(x) and x >= 0 for x in positions.values())
        and result["cash"] >= 0,
        "POSITION_OR_CASH",
    )
    balance_error = relative_error(nav * fsum(positions.values()) + result["cash"], nav)
    required(balance_error <= NAV_TOL, "CLOSING_NAV_BALANCE")
    if witness is not None:
        prior = "FLAT" if account.substitutions else "STRICT"
        status = "FLAT" if account.substitutions or unknown else "STRICT"
        required(
            witness["ready"] == str(job["ready"]) and witness["prior"] == prior
            and witness["status"] == status and witness["missing"] == str(unknown),
            "CONTROL_CALENDAR_STATUS",
        )

    cost_usd = old_nav * (1 - a)
    buys, sells = (point[k] for k in ("buys", "sells"))
    entry = int(not any(account.positions.values()) and buys > 0)
    cash_exit = int(not job["ready"] and sells > 0)
    carried_cost = (account.carried_cost_usd + cost_usd) * (multiplier / a)
    required(isfinite(carried_cost), "CARRY_COST")
    delta = (
        old_nav * buys, old_nav * sells, point["turnover"], old_nav * point["commission"],
        old_nav * point["slippage"], cost_usd, entry * cost_usd, cash_exit * cost_usd,
    )
    required(all(isfinite(d) for d in delta), "NONFINITE_TOTALS")

    for key, value in zip(TOTAL_FIELDS, delta, strict=True):
        account.totals[key] += value
    for key, value in {**checks, "nav_balance_relative": balance_error}.items():
        account.checks[key] = max(account.checks[key], value)
    account.nav = nav
    account.positions = positions
    account.carried_cost_usd = carried_cost
    account.peak = max(account.peak, nav)
    account.drawdown = max(account.drawdown, 1 - nav / account.peak)
    account.months += 1
    account.substitutions += int(unknown > 0)
    if unknown and not account.first_flat:
        account.first_flat = job["end"]
    account.cash_months += int(not job["ready"])
    account.entries += entry
    account.cash_exits += cash_exit


def snapshot(account):
    data = {
        "status": account.status,
        "reason": account.reason,
        "months": account.months,
    }
    if account.status != "OK" or not account.months:
        return data
    return {
        **data,
        "nav": account.nav,
        "cagr": (account.nav / START_NAV) ** (12 / account.months) - 1,
        "drawdown": account.drawdown,
        "substitutions": account.substitutions,
        "first_flat": account.first_flat,
        "cash_months": account.cash_months,
        "entries": account.entries,
        "cash_exits": account.cash_exits,
        **account.totals,
        "turnover_usd": fsum((account.totals["buys_usd"], account.totals["sells_usd"])),
        "carried_cost_usd": account.carried_cost_usd,
        "carrying_effect_usd": account.carried_cost_usd - account.totals["cost_usd"],
        **account.checks,
    }


def replay(root, cases, *, witness=None, source=feed, horizons=HORIZONS):
    """Один календарный проход для набора независимых книг"""
    accounts = {(case, book): Account() for case in cases for book in source.BOOKS}
    records = iter(source.records(root))
    outcomes = iter(source.outcomes(root))
    results = {}
    events = []
    last = source.CALENDAR[0]

    def mark(key, day, end, status, reason):
        account = accounts[key]
        if account.status != "OK":
            return
        account.status, account.reason = status, reason
        case, book = key
        events.append({"case": case.key, "book": book, "day": day, "end": end, "status": status, "reason": reason})

    def halt(day, end, status, reason):
        for key in accounts:
            mark(key, day, end, status, reason)

    for day, end in zip(source.DAYS, source.CALENDAR[1:], strict=True):
        if not any(account.status == "OK" for account in accounts.values()):
            break
        try:
            job, orders, _ = next(records)
            required((job["day"], job["end"]) == (day, end), "RECORD_DATE")
            required(set(orders) == set(source.BOOKS), "RECORD_BOOKS")
        except OSError:
            halt(day, end, "UNKNOWN", "RECORDS_UNAVAILABLE")
            break
        except Stop as exc:
            halt(day, end, "STOP", str(exc))
            break
        except (ValueError, KeyError, TypeError, StopIteration, EOFError):
            halt(day, end, "STOP", "RECORDS_INVALID")
            break

        points = {}
        for (case, book), account in accounts.items():
            if account.status != "OK":
                continue
            try:
                points[(case, book)] = plan_point(job, orders[book], account, case)
            except Stop as exc:
                mark((case, book), day, end, "STOP", str(exc))

        if not points:
            break

        try:
            outcome = next(outcomes)
            required((outcome["start"], outcome["day"]) == (day, end), "OUTCOME_DATE")
            returns = source.actual(job, outcome)
            required(len(returns) == len(job["keys"]), "OUTCOME_SHAPE")
        except (OSError, StopIteration):
            halt(day, end, "UNKNOWN", "OUTCOME_UNAVAILABLE")
            break
        except Stop as exc:
            halt(day, end, "STOP", str(exc))
            break
        except (ValueError, KeyError, TypeError, EOFError):
            halt(day, end, "STOP", "OUTCOME_INVALID")
            break

        for (case, book), (point, checks) in points.items():
            row = witness.get((book, day, end)) if witness is not None else None
            try:
                if case == CONTROL and witness is not None:
                    required(row is not None, "CONTROL_CALENDAR_KEY")
                close_month(accounts[(case, book)], job, point, returns, checks, row)
            except Stop as exc:
                mark((case, book), day, end, "STOP", str(exc))
        last = end
        if end in horizons:
            results[end] = {key: snapshot(account) for key, account in accounts.items()}

    for end in horizons:
        if end not in results:
            halt(last, end, "UNKNOWN", "HORIZON_NOT_REACHED")
            results[end] = {key: snapshot(account) for key, account in accounts.items()}
    return results, events
