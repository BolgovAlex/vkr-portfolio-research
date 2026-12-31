"""Два порядка разложения логарифмического роста R134"""

from dataclasses import dataclass
from math import fsum, isfinite, log, log1p


BP = 10_000
TOL = 1e-10
NAV_TOL = 1e-9
MONTHLY_THRESHOLD = log1p(0.005) / 12


@dataclass(frozen=True)
class Decision:
    nav: float
    x: tuple[float, ...]
    stock: float
    q: float
    log_fee: float
    prior: str


@dataclass(frozen=True)
class Closed:
    nav_open: float
    nav_end: float
    q: float
    r: float | None
    log_fee: float
    log_net: float
    substituted: bool


@dataclass(frozen=True)
class Effects:
    total: float
    fee: float
    q_first: float
    r_second: float
    r_first: float
    q_second: float
    equity_share: float
    selection: float
    residual_qr: float
    residual_rq: float
    residual_mean: float


class Refusal(ValueError):
    def __init__(self, reason, status="STOP"):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def decision(row, n, fee_rate, incoming=None):
    """Зафиксировать предрасходные веса и комиссию на сигнале"""
    nav, x, c, e = row["nav"], tuple(row["x"]), tuple(row["c"]), row["e"]
    fee, turnover, prior = row["fee"], row["turnover"], row["prior"]
    require(number(nav) and nav > 0 and prior in ("STRICT", "FLAT"), "SIGNAL_NAV_OR_PHASE")
    if incoming is not None:
        previous_nav, previous_phase = incoming
        require(abs(nav / previous_nav - 1) <= NAV_TOL and prior == previous_phase, "STATE_CARRY")
    require(len(x) == len(c) == n and all(number(v) and v >= 0 for v in (*x, *c, e, fee, turnover)),
            "WEIGHTS_OR_EXPENSE")
    require(fsum(c) + e <= 1 + TOL and abs(turnover - fsum((e, *(abs(a - b) for a, b in zip(x, c))))) <= TOL,
            "TURNOVER_IDENTITY")
    require(fee < 1 and abs(fee_rate * turnover - fee) <= TOL, "FEE_IDENTITY")
    stock = fsum(x)
    a = 1 - fee
    require(stock <= 0.8 * a + TOL and all(v <= 0.1 * a + TOL for v in x), "EXPENSE_LIMITS")
    return Decision(float(nav), x, stock, stock / a, log1p(-fee), prior)


def close(book, returns, row, *, strict):
    """Получить доходность условной корзины и проверить фактический множитель модели"""
    require(len(book.x) == len(returns), "OUTCOME_SHAPE")
    require(all(r is None or (number(r) and r >= -1) for r in returns), "OUTCOME_VALUE")
    raw_missing = fsum(weight for weight, r in zip(book.x, returns) if r is None)
    if strict and raw_missing > 0:
        raise Refusal("STRICT_POSITIVE_WEIGHT_WITHOUT_OUTCOME", "UNKNOWN")
    recorded = row["missing_weight"]
    require(number(recorded) and recorded >= 0 and (recorded > 0) == (raw_missing > 0)
            and abs(recorded - raw_missing) <= TOL, "MISSING_WEIGHT_IDENTITY")
    multiplier, nav = row["multiplier"], row["nav"]
    require(number(multiplier) and multiplier > 0 and number(nav) and nav > 0, "CLOSE_NAV")
    r = (fsum((w / book.stock) * value for w, value in zip(book.x, returns) if value is not None)
         if book.stock else None)
    direct = log(multiplier)
    identity = fsum((book.log_fee, log_factor(book.q, r))) if r is not None else book.log_fee
    require(abs(identity - direct) <= TOL, "MONTHLY_LOG_IDENTITY")
    require(abs(nav / (book.nav * multiplier) - 1) <= NAV_TOL, "CLOSE_NAV_IDENTITY")
    return Closed(book.nav, nav, book.q, r, book.log_fee, direct, raw_missing > 0)


def log_factor(q, r):
    require(number(q) and number(r) and q >= 0 and 1 + q * r > 0, "LOG_DOMAIN")
    return log1p(q * r)


def decompose(left, right):
    """Разложить разность первой книги минус вторая, заменяя долю и корзину"""
    qx, qy = left.q, right.q
    rx, ry = left.r, right.r
    require((rx is None) == (qx == 0) and (ry is None) == (qy == 0), "BASKET_SCOPE")
    if rx is None:
        rx = ry
    if ry is None:
        ry = rx
    if rx is None:
        rx = ry = 0.0
    base = log_factor(qy, ry)
    q_only = log_factor(qx, ry)
    r_only = log_factor(qy, rx)
    target = log_factor(qx, rx)
    q_first, r_second = q_only - base, target - q_only
    r_first, q_second = r_only - base, target - r_only
    q, r = (q_first + q_second) / 2, (r_first + r_second) / 2
    fee = left.log_fee - right.log_fee
    total = left.log_net - right.log_net
    residuals = tuple(
        total - fsum((fee, a, b))
        for a, b in ((q_first, r_second), (q_second, r_first), (q, r))
    )
    require(max(map(abs, residuals)) <= TOL, "DECOMPOSITION_IDENTITY")
    return Effects(total, fee, q_first, r_second, r_first, q_second, q, r, *residuals)


def dominant(share, selection):
    return "SELECTION" if abs(selection) > abs(share) else "EQUITY_SHARE"


def conclusion(point, lower, upper):
    """Применить только статистическое правило роста S01"""
    d = MONTHLY_THRESHOLD
    if point >= d and lower > 0:
        return "CANDIDATE"
    if point <= -d and upper < 0:
        return "CONTROL"
    if -d < lower <= upper < d:
        return "PRACTICALLY_EQUAL"
    return "INCONCLUSIVE"
